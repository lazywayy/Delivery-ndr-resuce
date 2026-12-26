# Project Audit Report — Dellivery AI NDR Rescue

## 1. Gaps Identified & Fixed During Audit
| Area | Finding | Fix Applied |
|------|---------|-------------|
| **Eval Endpoint Contract (`POST /api/eval/conversations`)** | Did not accept evaluator-supplied `tms_api_key` or fetch remote shipment/NDR for unknown AWBs. | Added `tms_api_key` to `EvalStartRequest`, built per-request tenant-scoped `TMSClient` backed by in-memory `TenantKeyVault` (never written to DB/logs), and added `_sync_remote_shipment_and_ndr()` calling `GET /v1/shipments/{awb}` + `GET /v1/ndr?awb=`. |
| **Lost-Response Idempotency Recovery** | `ResolutionTools` did not reconcile `uncertain` writes after timeout/lost response or run read-after-write verification. | Added `uncertain` & `verified` states on `IdempotencyRecord`, read-after-write verification (`GET /v1/shipments/{awb}`), automatic `reconcile_uncertain_operation()`, and explicit `POST /api/ops/reconcile`. Tested with simulated `ReadTimeout`. |
| **Automatic NDR Processing** | No webhook ingestion endpoint or background polling loop existed. | Added `POST /api/webhooks/ndr` (with `X-Webhook-Secret` / HMAC verification), deduplication, opt-out check, single active conversation guard, and `BackgroundWorker` poller. |
| **Automatic Reminder Scheduling** | Reminders were only manual API triggers with no persistent schedule. | Added `next_reminder_at`, `reminder_sent_at`, `expires_at` on `Conversation`, `process_due_reminders()`, `POST /api/ops/run-reminders`, and background scheduler loop (survives restarts, max 1 reminder). |
| **Application Security & Auth** | Ops endpoints lacked authentication/RBAC; CORS was `*`; no request size limit; `tms_api_key`/pincodes weren't masked in regex. | Added `backend/security/auth.py` (`X-Operator-Key`, `X-Operator-Id`, `operator`/`admin` roles), restricted `CORS_ALLOWED_ORIGINS`, `1 MB` request size middleware (`413`), enhanced PII/API-key/pincode masking, and `guaranteed delivery`/`compensation` guardrails. |
| **Tamil Prepaid NLU** | 3/31 `prepaid` conversations missed `"பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?"`. | Added `ஆன்லைனில்` and `செலுத்தலாமா` to `PREPAID_RE` in `backend/agent/nlu.py`. |
| **Ops Dashboard KPIs & Charts** | Missing contacted count, reattempt/address/prepaid splits, avg resolution time, RTO cost avoided, language & AI-vs-human charts, and operator auth UI. | Upgraded `compute_metrics()` and `frontend/ops_dashboard.py` with full real-DB KPIs, charts, operator ID/key sidebar, reminder trigger, and reconcile button. |

## 2. Unverified / External Blockers
- **Live TMS Sandbox (`https://d2fx6o52qv8n2b.cloudfront.net`):** `GET /` returns `200 OK`, but `POST /v1/sandbox/tenants` returned `HTTP 500 {"error":{"code":"INTERNAL","message":"Unexpected error"}}` during both initial build and audit check (2026-12-26). Live end-to-end sandbox write verification is therefore **BLOCKED** pending external recovery or a working `TMS_API_KEY`.
- **Live AWS EC2 Deployment:** No AWS credentials/host are available in this workspace. Deployment assets (`Dockerfile`, `docker-compose.yml`, `deploy/aws/*`) are complete and ready to run.
