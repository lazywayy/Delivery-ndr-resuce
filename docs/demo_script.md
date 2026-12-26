# Demo Script — Dellivery AI NDR Rescue (5 Minutes)

1. **Problem & Architecture (30s):** Show `docs/discovery.md` and `docs/architecture.md` — 18% COD first-attempt failures, manual desk reaches 35%, target RTO < 24%, cost ≤ ₹10/rescued shipment.
2. **Customer Chat Simulator (90s):** Open `http://localhost:8501` (or `https://<host>/chat`).
   - Run a **Hinglish re-attempt** (`CUSTOMER_NOT_REACHABLE` → *"Main ghar pe nahi tha, parso subah theek hai"* → *"Haan sahi hai"*).
   - Run an **invalid pincode retry in Tamil** (`ADDRESS_ISSUE` → 5-digit pincode rejected → 6-digit pincode accepted → confirmed).
   - Run a **discount guardrail** (*"Give me 20% discount"* → politely declined, offers re-attempt/prepaid/RTO).
   - Run **`STOP` opt-out** → confirms once and suppresses all future replies.
3. **Operations Dashboard (90s):** Open `http://localhost:8502` (or `https://<host>/`).
   - Show live KPIs (Rescued, RTO, Cost/Rescued, Duplicate Writes = 0).
   - Inspect shipment timeline & PII-masked customer phone.
   - Toggle **Human Takeover**, send a manual operator reply, verify AI pauses.
   - Open **TMS Audit & Idempotency** tab showing `Idempotency-Key` records and redacted payloads.
4. **Tests & 300-Conversation Eval Harness (60s):** Show `pytest -v` (18/18 passed) and `evals/run_eval.py` report (`eval_report.json`).
