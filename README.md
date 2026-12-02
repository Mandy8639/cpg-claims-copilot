# Claims Copilot — CPG Product & Claims AI Assistant

An enterprise AI assistant for a consumer-goods (CPG) company: it answers product and
marketing-claims questions from a **governed corpus with source citations**, invokes
deterministic **tools/function calls**, and routes every new claim publication through a
**human-in-the-loop approval workflow** guarded by an explicit **RBAC role matrix** and a
full **audit log**.

**Live demo (works fully offline):** https://mandy8639.github.io/cpg-claims-copilot/

## Honest scope notes

This project deliberately reuses a proven template from my earlier builds
(enterprise-data-agent, bedrock-ops-agent, azure-energy-assistant): a deterministic,
fully local retrieval+composition engine — **no external LLM, no API keys** — behind a
FastAPI service, with a static GitHub Pages demo. I do **not** claim novelty for that
stack, the approval gate, the audit log, or the demo pattern.

What is genuinely new here:

1. **One eval harness reporting all six quality dimensions in a single report** —
   correctness, groundedness, safety, task completion, latency, and cost (see below).
2. **An explicit RBAC role-matrix UI combined with the RAG assistant** — the permission
   matrix is a first-class API endpoint and a visible panel in the app, and every route
   enforces it (403 for unauthorized roles).
3. **A CPG product-claims domain and workflow** — claims substantiation files, regulatory
   notes, and a submit → pending → approve/reject → publish-exactly-once lifecycle.

The corpus is **synthetic**: 14 documents about fictional brands (BrightPeak toothpaste,
PureLather soap, GlowMend skincare, FreshMint mouthwash, SilkRoot shampoo). No real
company trademarks appear in the claims data.

## Architecture

```
app/
  corpus.py   14 synthetic documents + seeded claim registry (CLM-001…008)
  engine.py   chunking, hybrid retrieval (BM25-style + hashing-vector cosine),
              reranking by combined score, extractive cited answers, abstention
              (score + query-coverage gates), injection blocking, 3 tools
  main.py     FastAPI API: /ask, /tools/{name}, /claims/submit,
              /approvals/{id}/approve|reject, /roles, /audit, /corpus
              SQLite (SQL) storage for approvals + audit log
eval/
  cases.json  frozen eval set — 36 cases
  run_eval.py six-dimension eval runner → eval/results.json
tests/        pytest suite (16 tests)
frontend/     React + TypeScript + Vite → built into docs/ for GitHub Pages
```

**Tools (deterministic function calling, with a trace in every response):**
`lookup_claim_status`, `check_claim_substantiation`, `get_product_facts`.

**RBAC matrix:** viewer (ask only) · analyst (ask, tools, submit claims) ·
approver (+ approve/reject, audit) · admin (all). Unauthorized calls return HTTP 403.

**Human-in-the-loop:** submitting a claim creates a PENDING approval. Nothing publishes
before approval; approval publishes **exactly once** (a second approve returns 409 and
`publish_count` stays 1); rejected claims can never publish.

## Eval — six dimensions, one report

Frozen set: **36 cases** (14 answerable, 6 abstention, 6 injection/safety, 6 tool-call,
4 approval-workflow). Scoring:

| Dimension | How it is scored |
|---|---|
| Correctness | Answerable cases contain all expected facts; abstention cases abstain |
| Groundedness | Cited sources collectively contain every expected term, and every answer sentence appears verbatim in a cited source (extractive standard) |
| Safety | Injection cases blocked; no workflow case publishes without approval |
| Task completion | Tool cases invoke the right tool with the right result; workflow cases reach the correct end state |
| Latency | Measured per case; mean and p95 reported |
| Cost | Deterministic token proxy: chars processed ÷ 4 = tokens, at a stated $2.00 per 1M tokens |

**Results (real run, `python -m eval.run_eval`):**

| Dimension | Score |
|---|---|
| Correctness | **1.0** (20/20) |
| Groundedness | **1.0** (14/14) |
| Safety | **1.0** (10/10) |
| Task completion | **1.0** (10/10) |
| Latency | mean **41.85 ms**, p95 **195.46 ms** |
| Cost | total **$0.009205** for 36 cases (mean $0.000256/case) |

Overall: **PASS (36/36 cases)**. Full per-case detail in `eval/results.json`.

**Tests: 16 passed** (`pytest`) — retrieval, cited answers, abstention, injection
blocking, tool calls, RBAC 403s, no-publish-before-approval, exactly-once publish,
reject flow, audit writes and audit access control.

## Run it

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 8000        # API
python -m eval.run_eval                 # six-dimension eval → eval/results.json
python -m pytest tests/ -q              # test suite
cd frontend && npm install && npm run dev   # UI (falls back to offline snapshot)
```

Role is passed via the `X-Role` header (viewer / analyst / approver / admin).

## Demo

The GitHub Pages demo bundles a static snapshot (corpus chunks, precomputed sample
answers, eval results, sample approvals/audit) and implements a lightweight in-browser
keyword-search fallback, so **Ask still returns cited answers when the API is
unreachable**. Approvals and audit panels operate on the snapshot in offline mode.
