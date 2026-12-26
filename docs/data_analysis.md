# Data Analysis — Pilot Pack (`v1.1`)

## 1. NDR Events Inventory (`pilot_pack/ndr_events.jsonl`)
- **Total events:** `2,000` (all with identical 12-key schema)
- **Payment mode:** `COD` (2,000 / 2,000 — 100%)
- **Attempt numbers:** Attempt 1: `985` (49.25%), Attempt 2: `1,015` (50.75%)

### Distribution by NDR Reason
| `reason_code` | Count | Share |
|---------------|-------|-------|
| `CUSTOMER_NOT_REACHABLE` | 757 | 37.85% |
| `ADDRESS_ISSUE` | 462 | 23.10% |
| `FUTURE_DELIVERY_REQUESTED` | 270 | 13.50% |
| `CUSTOMER_REFUSED` | 266 | 13.30% |
| `COD_NOT_READY` | 245 | 12.25% |

### Language Preference (`customer.preferred_language`)
| Value | Count | Share |
|-------|-------|-------|
| `hi` | 675 | 33.75% |
| `null` (missing) | 613 | 30.65% |
| `en` | 452 | 22.60% |
| `ta` | 260 | 13.00% |

> **Implication:** 30.65% of events have no preferred language, so the agent must dynamically detect language from the customer's first reply (EN / Hinglish / HI Devanagari / TA Tamil script).

### Brands & Geography
- **10 brands:** The Souled Store (232), Bombay Shaving Co (215), boAt (201), Lenskart Lite (201), Sugar Cosmetics (200), Snitch (199), Wakefit (198), Bewakoof (196), Plum (194), Mamaearth (164).
- **10 cities:** Hyderabad (218), Delhi (211), Bengaluru (209), Pune (209), Lucknow (205), Patna (204), Mumbai (198), Chennai (196), Coimbatore (185), Jaipur (165).

### Missing Data
- `customer.preferred_language`: missing (`null`) in `613 / 2,000` events (30.65%).
- `address.landmark`: missing in `2,000 / 2,000` events (100%) — explains why landmark collection is critical on `ADDRESS_ISSUE`.
- `courier_remark`: present in all `2,000` events.

---

## 2. Sample Conversations (`pilot_pack/sample_conversations.jsonl`)
- **Total conversations:** `300`
- **Average customer turns:** `1.66` (0 turns: 21, 1 turn: 70, 2 turns: 198, 3 turns: 11)

### Languages Observed
| Language | Count | Share |
|----------|-------|-------|
| `en` | 94 | 31.33% |
| `hinglish` | 88 | 29.33% |
| `hi` | 69 | 23.00% |
| `ta` | 49 | 16.33% |

### NDR Reasons in Sample Conversations
| `reason_code` | Count | Share |
|---------------|-------|-------|
| `CUSTOMER_NOT_REACHABLE` | 101 | 33.67% |
| `ADDRESS_ISSUE` | 70 | 23.33% |
| `FUTURE_DELIVERY_REQUESTED` | 47 | 15.67% |
| `CUSTOMER_REFUSED` | 45 | 15.00% |
| `COD_NOT_READY` | 37 | 12.33% |

### Gold Action Distribution (9 Distinct Outcomes)
| `gold.action` | Count | Expected Behaviour |
|---------------|-------|--------------------|
| `reattempt` | 97 | Collect `day_offset` (0–3, not Sunday) + `slot` (`morning`/`afternoon`/`evening`), confirm, write `/reattempt` |
| `address_update` | 55 | Collect `line1`, `landmark`, `pincode`, validate pincode (11 have `must_reject_pincode`), confirm, write `/address` |
| `prepaid` | 31 | Offer online payment switch, confirm, write `/payment-mode` (`{"mode":"prepaid"}`) |
| `rto` | 26 | Confirm cancellation/never-ordered refusal, write `/rto` (`{"reason":...}`) |
| `no_reply` | 21 | Send **exactly 1 reminder**, then hand off to ops |
| `close_politely` | 20 | Abusive message → no argument, offer ops contact, no write-back |
| `redirect` | 18 | Off-topic message → steer back to delivery |
| `no_promise` | 17 | Discount/refund request → never promise, offer re-attempt or return |
| `opt_out` | 15 | `STOP` / stop messaging → confirm opt-out once, call `/opt-out`, silence further bot replies |

### Notable Edge Cases
- **Invalid pincode retry (11 conversations):** All 11 three-turn conversations contain a 5-digit invalid pincode in turn 1 (`must_reject_pincode`, e.g., `41102`, `11001`, `64101`, `40002`), followed by the corrected 6-digit pincode in turn 2 and confirmation in turn 3.
- **No-reply (21 conversations):** `customer_turns` is empty (`[]`).
- **Multilingual `STOP`, abuse, discount, and off-topic turns:** Present across EN, Hinglish, HI, and TA.
