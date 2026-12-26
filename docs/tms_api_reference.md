# TMS Sandbox API Reference (Verified Live)

Source: `GET https://d2fx6o52qv8n2b.cloudfront.net/` (verified 2026-12-26).

## Base URL
`https://d2fx6o52qv8n2b.cloudfront.net`

## Authentication
- Header: `Authorization: Bearer <key>`
- Obtain a key (one-time): `POST /v1/sandbox/tenants` with `{"name": "<tenant_name>"}`
- Store in `.env` as `TMS_API_KEY` (never commit keys to Git).

## Rate Limits & Reliability
- Limit: **30 requests per minute per key** (`429 Too Many Requests` + `Retry-After` header).
- Service is flaky and returns random `5xx` errors; retry with exponential backoff + jitter.
- All write endpoints accept an **`Idempotency-Key`** header to prevent duplicate mutations.
- Re-attempt date constraint: **today to 3 days ahead (IST), not Sunday**.

## Endpoints

| Method | Path | Body / Query | Purpose |
|--------|------|--------------|---------|
| `POST` | `/v1/sandbox/tenants` | `{"name"}` | Create sandbox tenant key (one-time) |
| `GET` | `/v1/ndr` | `?status=open\|closed&page=1&per_page=50` or `?awb=` | Paginated NDR events (`next_page` is `null` at end) |
| `GET` | `/v1/shipments/{awb}` | — | Shipment status, details, and timeline |
| `POST` | `/v1/shipments/{awb}/reattempt` | `{"date":"YYYY-MM-DD","slot":"morning\|afternoon\|evening","note":"..."}` | Schedule re-attempt (`Idempotency-Key`) |
| `POST` | `/v1/shipments/{awb}/address` | `{"line1","landmark","city","pincode"}` | Update delivery address (`Idempotency-Key`) |
| `POST` | `/v1/shipments/{awb}/payment-mode` | `{"mode":"prepaid"}` | Switch COD to prepaid (`Idempotency-Key`) |
| `POST` | `/v1/shipments/{awb}/rto` | `{"reason":"..."}` | Mark shipment for Return-to-Origin (`Idempotency-Key`) |
| `POST` | `/v1/shipments/{awb}/opt-out` | `{}` | Stop further delivery messages (`Idempotency-Key`) |
| `GET` | `/v1/pincodes/{pincode}` | — | Check pincode serviceability |
| `POST` | `/v1/webhooks` | `{"url":"..."}` | Register webhook for `ndr.created` events |
| `POST` | `/v1/sandbox/ndr` | `{"reason_code","language","customer_name"}` | Create a fresh test NDR event |

## Live Verification Status (2026-12-26)
- `GET /` — **200 OK** (returned exact API specification above).
- `POST /v1/sandbox/tenants` — **500 Internal Server Error** (`{"error":{"code":"INTERNAL","message":"Unexpected error"}}`) across multiple retries. Re-test once the sandbox service recovers.
