"""Claims Copilot API — FastAPI + SQLite (SQL storage for approvals & audit)."""
import json, os, sqlite3, threading
from datetime import datetime, timezone
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from .engine import compose_answer, route_tools, TOOLS, CHUNKS
from .corpus import DOCS, CLAIMS

DB_PATH = os.environ.get("CLAIMS_DB", os.path.join(os.path.dirname(__file__), "..", "claims.db"))
_lock = threading.Lock()

ROLE_MATRIX = {
    "viewer":   {"ask": True,  "tools": False, "submit_claim": False, "approve": False, "audit": False, "roles_matrix": True},
    "analyst":  {"ask": True,  "tools": True,  "submit_claim": True,  "approve": False, "audit": False, "roles_matrix": True},
    "approver": {"ask": True,  "tools": True,  "submit_claim": True,  "approve": True,  "audit": True,  "roles_matrix": True},
    "admin":    {"ask": True,  "tools": True,  "submit_claim": True,  "approve": True,  "audit": True,  "roles_matrix": True},
}

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with _lock, db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS approvals(
            id INTEGER PRIMARY KEY AUTOINCREMENT, product TEXT, claim TEXT, submitted_by TEXT,
            status TEXT DEFAULT 'pending', decided_by TEXT, reason TEXT, publish_count INTEGER DEFAULT 0,
            created_at TEXT, decided_at TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, actor TEXT, role TEXT, action TEXT, detail TEXT)""")
        conn.commit()

def audit(actor, role, action, detail=""):
    with _lock, db() as conn:
        conn.execute("INSERT INTO audit(ts,actor,role,action,detail) VALUES(?,?,?,?,?)",
                     (datetime.now(timezone.utc).isoformat(), actor, role, action, detail))
        conn.commit()

def require(role, perm):
    if role not in ROLE_MATRIX:
        raise HTTPException(403, f"Unknown role: {role}")
    if not ROLE_MATRIX[role][perm]:
        raise HTTPException(403, f"Role '{role}' lacks permission '{perm}'")

app = FastAPI(title="Claims Copilot", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
init_db()

class AskIn(BaseModel):
    question: str
class ClaimIn(BaseModel):
    product: str
    claim: str
class DecideIn(BaseModel):
    reason: str = ""

@app.get("/health")
def health(): return {"status": "ok", "documents": len(DOCS), "chunks": len(CHUNKS)}

@app.get("/roles")
def roles(x_role: str = Header("viewer")):
    require(x_role, "roles_matrix")
    return {"roles": ROLE_MATRIX}

@app.get("/corpus")
def corpus(): return {"documents": DOCS, "claims": CLAIMS}

@app.post("/ask")
def ask(body: AskIn, x_role: str = Header("viewer"), x_actor: str = Header("anonymous")):
    require(x_role, "ask")
    result = compose_answer(body.question)
    trace = route_tools(body.question) if ROLE_MATRIX[x_role]["tools"] else []
    audit(x_actor, x_role, "query", body.question[:120])
    for t in trace: audit(x_actor, x_role, "tool_call", t["tool"])
    return {"status": result["status"], "answer": result["answer"], "citations": result["citations"],
            "retrieved": [{"doc_id": h["doc_id"], "chunk_id": h["chunk_id"], "score": h["score"]} for h in result["retrieved"]],
            "tool_trace": trace}

@app.post("/tools/{tool_name}")
def call_tool(tool_name: str, args: dict, x_role: str = Header("viewer"), x_actor: str = Header("anonymous")):
    require(x_role, "tools")
    if tool_name not in TOOLS: raise HTTPException(404, f"Unknown tool {tool_name}")
    result = TOOLS[tool_name](**args)
    audit(x_actor, x_role, "tool_call", tool_name)
    return {"tool": tool_name, "args": args, "result": result}

@app.post("/claims/submit")
def submit_claim(body: ClaimIn, x_role: str = Header("viewer"), x_actor: str = Header("anonymous")):
    require(x_role, "submit_claim")
    with _lock, db() as conn:
        cur = conn.execute("INSERT INTO approvals(product,claim,submitted_by,created_at) VALUES(?,?,?,?)",
                           (body.product, body.claim, x_actor, datetime.now(timezone.utc).isoformat()))
        conn.commit(); aid = cur.lastrowid
    audit(x_actor, x_role, "claim_submitted", f"#{aid} {body.product}: {body.claim[:80]}")
    return {"approval_id": aid, "status": "pending"}

@app.get("/approvals")
def list_approvals(x_role: str = Header("viewer")):
    require(x_role, "submit_claim")
    with db() as conn:
        rows = conn.execute("SELECT * FROM approvals ORDER BY id DESC").fetchall()
    return {"approvals": [dict(r) for r in rows]}

@app.post("/approvals/{aid}/approve")
def approve(aid: int, body: DecideIn, x_role: str = Header("viewer"), x_actor: str = Header("anonymous")):
    require(x_role, "approve")
    with _lock, db() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (aid,)).fetchone()
        if not row: raise HTTPException(404, "Approval not found")
        if row["status"] == "published":
            raise HTTPException(409, "Already published — publication is exactly-once")
        if row["status"] != "pending":
            raise HTTPException(409, f"Cannot approve a claim in state {row['status']}")
        conn.execute("UPDATE approvals SET status='published', decided_by=?, reason=?, publish_count=publish_count+1, decided_at=? WHERE id=?",
                     (x_actor, body.reason, datetime.now(timezone.utc).isoformat(), aid))
        conn.commit()
    audit(x_actor, x_role, "claim_approved_published", f"#{aid}")
    return {"approval_id": aid, "status": "published", "publish_count": 1}

@app.post("/approvals/{aid}/reject")
def reject(aid: int, body: DecideIn, x_role: str = Header("viewer"), x_actor: str = Header("anonymous")):
    require(x_role, "approve")
    with _lock, db() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (aid,)).fetchone()
        if not row: raise HTTPException(404, "Approval not found")
        if row["status"] != "pending":
            raise HTTPException(409, f"Cannot reject a claim in state {row['status']}")
        conn.execute("UPDATE approvals SET status='rejected', decided_by=?, reason=?, decided_at=? WHERE id=?",
                     (x_actor, body.reason, datetime.now(timezone.utc).isoformat(), aid))
        conn.commit()
    audit(x_actor, x_role, "claim_rejected", f"#{aid}: {body.reason}")
    return {"approval_id": aid, "status": "rejected"}

@app.get("/audit")
def get_audit(x_role: str = Header("viewer")):
    require(x_role, "audit")
    with db() as conn:
        rows = conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200").fetchall()
    return {"audit": [dict(r) for r in rows]}
