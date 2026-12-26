# Assumptions

## Data & Domain Assumptions
1. Every NDR event belongs to one of 5 `reason_code` values: `CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `COD_NOT_READY`, `CUSTOMER_REFUSED`.
2. When `customer.preferred_language` is `null` (30.65% of events), the initial greeting uses English and the system switches immediately to the customer's detected language (`en`, `hi`, `hinglish`, `ta`) upon their first reply.
3. All pilot shipments are `COD` (`payment_mode: "COD"`). Switching to prepaid uses `POST /v1/shipments/{awb}/payment-mode` with `{"mode": "prepaid"}`.
4. Re-attempt dates must be between today and 3 days ahead in **IST (`Asia/Kolkata`)** and **never on Sunday**. If a requested offset lands on Sunday, the system shifts to the next valid non-Sunday day (or asks the customer to pick another valid date).
5. Original source files inside `pilot_pack/` are strictly read-only and never modified.

## TMS Sandbox API Assumptions
1. Live API contract verified directly from `https://d2fx6o52qv8n2b.cloudfront.net/` on 2026-12-26.
2. Live `POST /v1/sandbox/tenants` returned `500 {"error":{"code":"INTERNAL","message":"Unexpected error"}}` during verification; therefore, the TMS client supports:
   - **Live mode** whenever a valid `TMS_API_KEY` is provided in `.env`.
   - **Local sandbox fallback mode** (explicitly flagged in health/status and never misrepresented as live TMS verification) backed by `pilot_pack/ndr_events.jsonl` loaded into the local database so tests, evals, chat simulator, and ops dashboard work end-to-end.
3. Rate limiting uses a **token-bucket limiter capped at 25 req/min** (safety margin below the documented 30 req/min limit).
4. Every write operation uses a deterministic UUID v4 `Idempotency-Key` persisted **before** sending; retries after timeout/`5xx`/`429` **always reuse the same key**.

## AI, Safety & Compliance Assumptions
1. LLM provider is configurable (`openai`, `gemini`, or `none`). When no `LLM_API_KEY` is configured (`LLM_PROVIDER=none`), the agent uses a modular deterministic multilingual NLU + response generator covering EN, HI, Hinglish, and TA.
2. PII (phone numbers, addresses, emails, customer names) is masked before any LLM prompt and before writing logs or `tms_audit` records.
3. No refund, discount, or free-delivery promise is ever made automatically.
4. `STOP` opt-out triggers an immediate one-time confirmation, records `opt_out = true`, invokes `POST /v1/shipments/{awb}/opt-out` (when connected), and suppresses all future outbound messages.
5. `no_reply` sends **at most 1 reminder**, then transitions the conversation to `handed_to_ops`.
6. Cost per rescued shipment is calculated as `(LLM API token cost + messaging cost estimate) / rescued_shipments`, defaulting to minimal cost in deterministic mode and configurable via `.env`.
