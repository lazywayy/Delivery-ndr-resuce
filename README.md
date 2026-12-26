# Dellivery — AI-Powered Delivery NDR Rescue

End-to-end AI-powered Cash-on-Delivery (COD) **Non-Delivery Report (NDR) Rescue** system built with **Python 3.12, FastAPI, SQLAlchemy (PostgreSQL/SQLite), HTTPX, Streamlit, Pytest, and Docker**.

## Capabilities
- **Multilingual Customer Agent:** English, Hindi (Devanagari), Hinglish (Roman script), and Tamil (native script).
- **All 5 NDR Workflows:** `CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE` (with 6-digit pincode validation & serviceability check), `FUTURE_DELIVERY_REQUESTED`, `COD_NOT_READY` (prepaid switch), `CUSTOMER_REFUSED` (RTO).
- **TMS Reliability:** Sliding-window rate limiter (≤ 25 req/min), `next_page` pagination, exponential backoff + jitter on `5xx`, `Retry-After` on `429`, and persistent `Idempotency-Key` reuse.
- **Safety & Compliance:** PII masking in LLM prompts & logs, `STOP` opt-out suppression, polite close on abuse, zero unauthorized refund/discount promises, and confirmation before every write-back.
- **No-Reply Policy:** Exactly **1 reminder**, then automatic handoff to ops.
- **Operations Dashboard:** Live searchable/filterable shipments, event timeline, conversation viewer, human takeover toggle, manual operator messaging, KPI & cost-per-rescued tracking (≤ ₹10 target), and audit/idempotency tables.
- **Evaluation Endpoints:** `POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages`.

## Repository Layout
```text
backend/
  config.py              # Pydantic settings (.env)
  logging_config.py      # Structured logs with PII redacting filter
  main.py                # FastAPI entrypoint + /health + startup seed
  security/              # PII masking & safety guardrails
  db/                    # SQLAlchemy models, repositories, read-only pilot seed
  integrations/          # Rate limiter, backoff retry, TMS HTTPX client
  agent/                 # Language templates, NLU, optional LLM client, tools, orchestrator
  api/                   # REST routes & mandatory /api/eval/* endpoints
frontend/
  customer_chat.py       # WhatsApp-style Streamlit simulator
  ops_dashboard.py       # Streamlit operations console
evals/
  run_eval.py            # 300-conversation evaluation harness
tests/                   # Pytest unit, safety, TMS, API & eval tests
deploy/aws/              # Caddyfile, EC2 bootstrap script, Free Tier guide
docs/                    # Discovery, data analysis, assumptions, TMS docs, architecture
pilot_pack/              # Read-only source dataset & client brief
```

## Quick Start (Local)
```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
copy .env.example .env

# 1. Start FastAPI backend
.venv\Scripts\uvicorn.exe backend.main:app --reload --port 8000

# 2. Start Customer Chat Simulator (new terminal)
$env:API_BASE_URL="http://localhost:8000"
.venv\Scripts\streamlit.exe run frontend/customer_chat.py --server.port 8501

# 3. Start Operations Dashboard (new terminal)
$env:API_BASE_URL="http://localhost:8000"
.venv\Scripts\streamlit.exe run frontend/ops_dashboard.py --server.port 8502
```

## Tests & 300-Conversation Eval Harness
```powershell
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\python.exe evals\run_eval.py
```

## Docker / AWS Deployment
```bash
cp .env.example .env
docker compose up -d --build
```
See [deploy/aws/README.md](deploy/aws/README.md) for the single-host AWS Free Tier EC2 setup.
