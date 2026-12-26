# Architecture — Dellivery AI NDR Rescue

## System Overview
```text
+--------------------+      +--------------------+
| Customer Chat UI   |      | Ops Dashboard UI   |
| Streamlit (:8501)  |      | Streamlit (:8502)  |
+---------+----------+      +---------+----------+
          |  API_BASE_URL             |  API_BASE_URL
          +-------------+-------------+
                        | HTTP / JSON
                        v
            +-----------------------+
            |   FastAPI Backend     |
            |       (:8000)         |
            |  /api/*  /api/eval/*  |
            +--+--------+--------+--+
               |        |        |
    +----------+   +----+----+   +--------------------+
    v              v         v                        v
+--------+  +-----------+  +---------------+  +---------------+
| SQLite |  | AI Agent  |  | Safety & PII  |  |  TMS Client   |
|  / PG  |  | EN/HI/    |  | Guardrails    |  | Rate limit    |
|  ORM   |  | Hingl/TA  |  | STOP, Abuse,  |  | Retry + Backoff|
+--------+  +-----------+  | No-Promise    |  | Idempotency   |
                           +---------------+  +-------+-------+
                                                      |
                                                      v
                                          Dellivery TMS Sandbox
```

## Key Design Decisions
1. **Strict Separation of Concerns:** Streamlit apps hold zero business or agent logic and talk to FastAPI strictly via `API_BASE_URL`.
2. **Idempotent Write-Backs:** Every TMS mutation persists a UUID v4 `Idempotency-Key` in `idempotency_records` before calling the API. Timeouts/`5xx`/`429` always reuse the same key.
3. **Dual-Mode NLU:** Works with configurable external LLMs (`openai`/`gemini`) **and** ships with a deterministic multilingual NLU covering EN, HI (Devanagari), Hinglish, and TA (Tamil) so tests, evals, and demos remain fast, deterministic, and well under the ₹10/rescue cost target.
4. **Local Sandbox Transparency:** If `TMS_API_KEY` is missing (or the remote sandbox returns `500`), `/health` explicitly reports `tms_mode: "local_sandbox"`.
5. **Single-Host Deployment:** Docker Compose runs `postgres`, `api`, `streamlit_chat`, `streamlit_ops`, and `caddy` on a single AWS EC2 instance for Free Tier efficiency.
