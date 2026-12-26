# Discovery — Dellivery NDR Rescue Pilot

## 1. Problem & Client Brief
Approximately **18% of Cash-on-Delivery (COD) shipments** fail on the first delivery attempt, generating a Non-Delivery Report (NDR). Dellivery's **40-person NDR desk in Gurugram** manually calls customers from a spreadsheet and reaches only **~35%** of them—often after the courier has already marked the shipment for Return-to-Origin (RTO). Each RTO costs the brand **INR 150–200** in two-way freight, driving brand churn.

**Pilot Objective:** Build an AI-powered NDR Rescue system that reaches every NDR customer within **30 minutes** via WhatsApp-style chat in their language (**English, Hindi, Hinglish, Tamil**), resolves fixable failures (new slot, corrected address, COD-to-prepaid), writes verified outcomes back to the TMS, and gives the NDR desk full visibility with instant human takeover.

## 2. Existing Workflow vs. Target Workflow
| Stage | Current (Manual) | Target (AI NDR Rescue) |
|-------|------------------|------------------------|
| Ingestion | Spreadsheet exports | Paginated TMS polling (`GET /v1/ndr`) + webhook support |
| Outreach | Manual calls (~35% reach) | Instant WhatsApp-style chat in customer's language |
| Resolution | Free-form notes | Guided slot/address/prepaid collection with pincode check & confirmation |
| Write-back | Delayed manual updates | Idempotent TMS API calls (`Idempotency-Key`) + verification |
| Silence | Repeated manual calls or missed | Exactly **1 reminder**, then hand off to ops desk |
| Exceptions | Ad-hoc escalation | Strict `STOP` opt-out, polite close on abuse, no-promise guardrails, human takeover |

## 3. User Roles & Requirements
| Role | Responsibilities | Key Touchpoints |
|------|------------------|-----------------|
| **Customer** | Reply in EN/HI/Hinglish/TA, share slot/address/prepaid choice, confirm, or send `STOP` | WhatsApp-style chat simulator |
| **NDR Desk Operator** | Monitor live NDR queue, inspect timeline/chat, take over conversations, handle escalations | Streamlit Operations Dashboard |
| **Ops Head (Ritu)** | Track RTO rate, rescue rate, median resolution time, and **cost per rescued shipment (target ≤ ₹10)** | Dashboard KPI metrics & analytics |
| **TMS Platform** | Source of truth for NDR events, shipments, pincode serviceability, and courier updates | FastAPI TMS integration client |

## 4. Pilot Scope & Non-Scope
- **In Scope:** All 5 NDR reasons (`CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `COD_NOT_READY`, `CUSTOMER_REFUSED`); 4 languages (EN, HI, Hinglish, TA); TMS polling with pagination/rate-limiting/retry/idempotency; pincode serviceability check; one reminder on no-reply; `STOP` opt-out; abuse & off-topic handling; zero unauthorized refund/discount promises; PII masking; ops dashboard with human takeover; eval endpoints & 300-conversation harness.
- **Out of Scope:** Live WhatsApp Business API provisioning (simulated via Streamlit chat), payment gateway checkout UI (TMS handles payment link), automated refunds/discounts, outbound AI voice calling (evaluated as optional bonus—deferred due to cost vs. ≤ ₹10/rescue target).

## 5. Success Metrics (4-Week Pilot Targets)
| Metric | Baseline | Target |
|--------|----------|--------|
| RTO rate on pilot brands | 31% | **< 24%** |
| Re-attempt success rate | ~35% reach | **> 70%** |
| Median time to resolve | Hours / post-RTO | **< 2 hours** (outreach < 30 min) |
| Cost per rescued shipment | Manual desk cost | **≤ ₹10** |
| Duplicate TMS writes | Incident last quarter | **0%** |
| Unmasked PII in LLM prompts/logs | — | **0** |

## 6. Key Risks & Mitigations
- **TMS flakiness & double-booking:** Token-bucket rate limiter (25 req/min < 30 limit), exponential backoff on `5xx`/`429`, persistent `Idempotency-Key` per logical write.
- **PII leakage:** Regex + structured PII masking before LLM calls and audit logging; reversible tokens stored only locally.
- **Unauthorized promises:** Hard policy guardrail blocking refund/discount/free-delivery promises and escalating cleanly.
- **Abusive/angry customers:** Immediate polite close with ops contact, zero argument, zero TMS write-back.
- **Low-resource script accuracy (HI/TA):** Explicit Unicode script detection + deterministic multilingual NLU fallback when no external LLM key is configured.
