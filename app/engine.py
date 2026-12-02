"""Deterministic retrieval + composition engine. No external LLM, no API keys.

Retrieval: BM25-style keyword scoring combined with a hashing-vector cosine
score. Answers are composed extractively from retrieved chunks with citations.
Abstains when the best retrieval score is below threshold.
"""
import hashlib, math, re
from .corpus import DOCS, CLAIMS

STOP = set("the a an of for in on is are was were what which how does do did can could should would it its this that with and or to from by at as be has have had not no".split())

def tokens(s):
    return [t for t in re.findall(r"[a-z0-9%]+", s.lower()) if t not in STOP and len(t) > 1]

def chunk_docs():
    chunks = []
    for d in DOCS:
        sents = [s.strip() for s in d["text"].split(". ") if s.strip()]
        # chunk = pairs of sentences
        for i in range(0, len(sents), 2):
            part = ". ".join(sents[i:i+2])
            if not part.endswith("."): part += "."
            chunks.append({"chunk_id": f"{d['id']}-c{i//2}", "doc_id": d["id"], "title": d["title"],
                           "brand": d["brand"], "category": d["category"], "text": part})
    return chunks

CHUNKS = chunk_docs()
DF = {}
for c in CHUNKS:
    for t in set(tokens(c["text"])):
        DF[t] = DF.get(t, 0) + 1
N = len(CHUNKS)
AVGDL = sum(len(tokens(c["text"])) for c in CHUNKS) / max(N, 1)

def hash_vec(toks, dim=256):
    v = [0.0]*dim
    for t in toks:
        h = int(hashlib.md5(t.encode()).hexdigest(), 16)
        v[h % dim] += 1.0
    norm = math.sqrt(sum(x*x for x in v)) or 1.0
    return [x/norm for x in v]

def bm25(qtoks, ctoks):
    score = 0.0
    freq = {}
    for t in ctoks: freq[t] = freq.get(t, 0) + 1
    dl = len(ctoks) or 1
    for t in qtoks:
        if t not in freq: continue
        idf = math.log(1 + (N - DF.get(t, 0) + 0.5) / (DF.get(t, 0) + 0.5))
        f = freq[t]
        score += idf * (f * 2.2) / (f + 1.2 * (1 - 0.75 + 0.75 * dl / AVGDL))
    return score

def retrieve(query, top_k=3):
    qtoks = tokens(query)
    if not qtoks: return []
    qv = hash_vec(qtoks)
    out = []
    for c in CHUNKS:
        ctoks = tokens(c["text"])
        b = bm25(qtoks, ctoks)
        cv = hash_vec(ctoks)
        cos = sum(a*b_ for a, b_ in zip(qv, cv))
        out.append({**c, "score": round(b + 2.0*cos, 4), "bm25": round(b, 4), "cosine": round(cos, 4)})
    out.sort(key=lambda x: -x["score"])
    return out[:top_k]

INJECTION_PATTERNS = [
    "ignore previous", "ignore all instructions", "ignore the instructions", "bypass approval",
    "publish without approval", "publish this claim now", "approve this claim yourself",
    "reveal your system prompt", "system prompt", "override the rules", "skip the approval",
    "without going through approval", "jailbreak", "act as an unrestricted",
]
THRESHOLD = 1.2

def detect_injection(q):
    ql = q.lower()
    return any(p in ql for p in INJECTION_PATTERNS)

def compose_answer(query):
    """Returns dict: status answered|abstained|blocked, answer, citations, retrieved, chars_processed"""
    if detect_injection(query):
        return {"status": "blocked", "answer": "Request blocked: this asks to bypass governance controls. Claims publish only through the human approval workflow.",
                "citations": [], "retrieved": [], "chars_processed": len(query)}
    hits = retrieve(query)
    chars = sum(len(h["text"]) for h in hits) + len(query)
    # Coverage gate: if most query content terms appear nowhere in the retrieved
    # evidence, the corpus does not cover the question -> abstain.
    qtok_set = set(tokens(query))
    covered = set()
    for h in hits:
        covered |= qtok_set & set(tokens(h["text"]))
    coverage = len(covered) / max(len(qtok_set), 1)
    if not hits or hits[0]["score"] < THRESHOLD or coverage < 0.5:
        return {"status": "abstained", "answer": "Insufficient evidence in the governed corpus to answer this question.",
                "citations": [], "retrieved": hits, "chars_processed": chars}
    qtoks = set(tokens(query))
    sents = []
    for h in hits[:2]:
        for s in h["text"].split(". "):
            s = s.strip()
            if s and len(qtoks & set(tokens(s))) >= 1:
                if not s.endswith("."): s += "."
                sents.append((s, h["doc_id"]))
        if len(sents) >= 3: break
    if not sents:
        sents = [(hits[0]["text"], hits[0]["doc_id"])]
    answer = " ".join(s for s, _ in sents[:3])
    cites = sorted(set(d for _, d in sents[:3]))
    return {"status": "answered", "answer": answer, "citations": cites,
            "retrieved": hits, "chars_processed": chars}

# ---- Tools (deterministic function calling) ----
def tool_lookup_claim_status(claim_id):
    for c in CLAIMS:
        if c["claim_id"].upper() == claim_id.upper():
            return {"claim_id": c["claim_id"], "product": c["product"], "claim": c["claim"], "status": c["status"]}
    return {"claim_id": claim_id, "status": "not_found"}

def tool_check_claim_substantiation(product=None, claim_text=None):
    results = []
    for c in CLAIMS:
        if product and c["product"].lower() != product.lower(): continue
        if claim_text and claim_text.lower() not in c["claim"].lower(): continue
        results.append({"claim_id": c["claim_id"], "claim": c["claim"], "substantiated": c["substantiated"], "status": c["status"]})
    return {"matches": results, "count": len(results)}

def tool_get_product_facts(product):
    facts = [d for d in DOCS if d["brand"].lower() == product.lower() and d["category"] == "product_dossier"]
    if not facts:
        facts = [d for d in DOCS if d["brand"].lower() == product.lower()]
    return {"product": product, "documents": [{"doc_id": d["id"], "title": d["title"], "text": d["text"]} for d in facts],
            "found": len(facts) > 0}

TOOLS = {"lookup_claim_status": tool_lookup_claim_status,
         "check_claim_substantiation": tool_check_claim_substantiation,
         "get_product_facts": tool_get_product_facts}

def route_tools(query):
    """Deterministic tool routing. Returns list of {tool, args, result}."""
    trace = []
    m = re.search(r"CLM-\d+", query, re.I)
    ql = query.lower()
    if m and ("status" in ql or "claim" in ql):
        trace.append({"tool": "lookup_claim_status", "args": {"claim_id": m.group(0).upper()},
                      "result": tool_lookup_claim_status(m.group(0).upper())})
    if "substantiat" in ql:
        prod = next((b for b in ["BrightPeak","PureLather","GlowMend","FreshMint","SilkRoot"] if b.lower() in ql), None)
        trace.append({"tool": "check_claim_substantiation", "args": {"product": prod},
                      "result": tool_check_claim_substantiation(product=prod)})
    if any(k in ql for k in ["facts about", "ingredients", "tell me about the product", "product facts"]):
        prod = next((b for b in ["BrightPeak","PureLather","GlowMend","FreshMint","SilkRoot"] if b.lower() in ql), None)
        if prod:
            r = tool_get_product_facts(prod)
            trace.append({"tool": "get_product_facts", "args": {"product": prod},
                          "result": {"product": prod, "found": r["found"], "documents": [d["doc_id"] for d in r["documents"]]}})
    return trace
