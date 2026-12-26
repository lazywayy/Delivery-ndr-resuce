# TMS Integration Plan — Delivery NDR Rescue

## Architecture
All TMS communication lives inside `backend/integrations/`:
- `retry.py`: Exponential backoff with full jitter, `Retry-After` handling, and token-bucket rate limiter (**25 req/min**, safely below the 30 req/min limit).
- `tms_client.py`: Async/sync reusable HTTPX client implementing all verified endpoints from `docs/tms_api_reference.md`.

## Reliability Rules
1. **Rate Limiting:** Token-bucket enforces ≤ 25 requests per rolling 60-second window.
2. **Pagination:** `GET /v1/ndr` follows `next_page` explicitly until `null`.
3. **Retries:**
   - `429`: Sleep `Retry-After` (seconds) and retry.
   - `5xx` / timeout / network error: Exponential backoff (`base=1s`, `max=32s`, full jitter), max 5 retries.
   - `400` / `401` / `403`: Do **not** retry; raise explicit typed errors (`TMSValidationError`, `TMSAuthError`).
4. **Idempotent Writes:**
   - Generate UUID v4 `Idempotency-Key` once per logical action (`shipment_awb`, `action_type`, `conversation_id`).
   - Persist key in `idempotency_records` table **before** sending.
   - On timeout/`5xx`/`429`, **reuse the exact same key**.
   - Return cached result if already succeeded — zero duplicate reschedules or updates.
5. **Audit Logging:** Every outbound call writes a PII-redacted record to `tms_audit`.
6. **Verification Before Confirmation:** Every customer confirmation message is sent only after the TMS write returns success (or is persisted as `confirmed` locally in fallback mode).
7. **Pincode Serviceability Gate:** Before calling `POST /v1/shipments/{awb}/address`, validate 6-digit Indian pincode format and call `GET /v1/pincodes/{pincode}`. Reject invalid/unserviceable pincodes politely and ask for a valid one.

## Fallback Mode Transparency
When `TMS_API_KEY` is absent or left at placeholder, the service operates in `local_sandbox` mode backed by the SQLite/PostgreSQL database seeded from `pilot_pack/ndr_events.jsonl`. The `/health` endpoint reports `tms_mode: "live"` or `"local_sandbox"` explicitly.
