"""Operations Dashboard for Dellivery NDR Rescue.

Backed by real database records via FastAPI (API_BASE_URL env var).
Provides KPI tracking, search/filtering, shipment details, timeline,
conversation history, human takeover, manual operator messaging, and audit logs.
"""

from __future__ import annotations

import os
import httpx
import pandas as pd
import streamlit as st

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")

st.set_page_config(
    page_title="Dellivery — NDR Ops Dashboard",
    page_icon="📦",
    layout="wide",
)


def _headers() -> dict[str, str]:
    hdrs: dict[str, str] = {}
    op_key = st.session_state.get("operator_key") or os.getenv("OPERATOR_API_KEY", "")
    op_id = st.session_state.get("operator_id") or "ops-analyst"
    if op_key:
        hdrs["X-Operator-Key"] = op_key
    if op_id:
        hdrs["X-Operator-Id"] = op_id
    return hdrs


def api_get(path: str, params: dict | None = None):
    resp = httpx.get(f"{API_BASE_URL}{path}", params=params, headers=_headers(), timeout=15.0)
    resp.raise_for_status()
    return resp.json()


def api_post(path: str, payload: dict | None = None):
    resp = httpx.post(f"{API_BASE_URL}{path}", json=payload or {}, headers=_headers(), timeout=15.0)
    resp.raise_for_status()
    return resp.json()


st.title("📦 Dellivery NDR Rescue — Operations Console")

with st.sidebar:
    st.header("Operator Session")
    st.session_state["operator_id"] = st.text_input("Operator ID", value=st.session_state.get("operator_id", "fatima-desk"))
    st.session_state["operator_key"] = st.text_input("Operator API Key (if auth enabled)", type="password", value=st.session_state.get("operator_key", ""))
    if st.button("Run Due Reminders", use_container_width=True):
        try:
            r = api_post("/api/ops/run-reminders")
            st.success(f"Checked: {r['checked']} | Reminded: {r['reminded']} | Escalated: {r['escalated']}")
        except Exception as exc:
            st.error(f"Reminder run failed: {exc}")
    if st.button("Reconcile Uncertain Writes", use_container_width=True):
        try:
            r = api_post("/api/ops/reconcile")
            st.success(f"Checked: {r['checked']}")
        except Exception as exc:
            st.error(f"Reconcile failed: {exc}")

try:
    health = api_get("/health")
    metrics = api_get("/api/metrics")
except Exception as exc:
    st.error(f"Cannot reach FastAPI backend at `{API_BASE_URL}`: {exc}")
    st.stop()

st.caption(
    f"Backend: `{health.get('status')}` | TMS Mode: `{health.get('tms_mode')}` | "
    f"LLM: `{health.get('llm_provider')}` (enabled: `{health.get('llm_enabled')}`)"
)

# ── Top KPI Row ───────────────────────────────────────────────────────────────
k1, k2, k3, k4, k5, k6 = st.columns(6)
k1.metric("Total NDR Shipments", metrics["total_shipments"])
k2.metric("Contacted / Pending", f"{metrics.get('customers_contacted', metrics['total_conversations'])} / {metrics['pending']}")
k3.metric("Rescued", metrics["rescued"], f"{metrics['rescue_rate_pct']}%")
k4.metric("RTO", metrics["rto"], f"{metrics['rto_rate_pct']}%")
k5.metric("Cost / Rescued (≤ ₹10)", f"₹{metrics['cost_per_rescued_inr']:.2f}")
k6.metric("RTO Cost Avoided", f"₹{metrics.get('rto_cost_avoided_inr', 0):.0f}")

m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Re-attempts", metrics.get("total_reattempts", 0))
m2.metric("Address Corrections", metrics.get("address_corrections", 0))
m3.metric("Prepaid Conversions", metrics.get("prepaid_conversions", 0))
m4.metric("Avg Resolve (min)", metrics.get("avg_resolution_minutes", 0.0))
m5.metric("Uncertain / Dup Writes", f"{metrics.get('uncertain_writes', 0)} / {metrics['duplicate_writes']}")

st.divider()

tab_queue, tab_convs, tab_analytics, tab_audit = st.tabs(
    ["Live Shipments & Takeover", "Conversations", "Analytics", "TMS Audit & Idempotency"]
)

# ── Tab 1: Live Shipments & Detail / Takeover ─────────────────────────────────
with tab_queue:
    c1, c2, c3, c4 = st.columns([2, 1, 1, 1])
    search = c1.text_input("Search AWB, customer, city, pincode, brand")
    status_filter = c2.selectbox(
        "Status",
        ["all", "ndr_open", "rescheduled", "address_updated", "prepaid_pending", "rto"],
    )
    reason_filter = c3.selectbox(
        "NDR Reason",
        ["all", "CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "COD_NOT_READY", "CUSTOMER_REFUSED"],
    )
    brands = api_get("/api/brands").get("brands", [])
    brand_filter = c4.selectbox("Brand", ["all"] + brands)

    res = api_get(
        "/api/shipments",
        params={
            "search": search or None,
            "status": status_filter,
            "reason_code": reason_filter,
            "brand": brand_filter,
            "limit": 100,
        },
    )
    items = res.get("items", [])
    st.caption(f"Showing {len(items)} of {res.get('total', 0)} shipments")

    if items:
        df = pd.DataFrame(items)[
            ["awb", "brand", "status", "reason_code", "city", "pincode", "cod_amount", "conversation_outcome", "human_takeover"]
        ]
        st.dataframe(df, use_container_width=True, height=280)

        selected_awb = st.selectbox("Inspect shipment AWB", [i["awb"] for i in items])
        if selected_awb:
            detail = api_get(f"/api/shipments/{selected_awb}")
            left, right = st.columns([1, 1])

            with left:
                st.subheader(f"Shipment `{detail['awb']}`")
                st.json(
                    {
                        "brand": detail["brand"],
                        "status": detail["status"],
                        "payment_mode": detail["payment_mode"],
                        "cod_amount": detail["cod_amount"],
                        "attempt_no": detail["attempt_no"],
                        "customer": detail["customer"],
                        "address": detail["address"],
                        "scheduled_date": detail["scheduled_date"],
                        "scheduled_slot": detail["scheduled_slot"],
                        "opted_out": detail["opted_out"],
                    }
                )
                st.markdown("**Event Timeline**")
                for ev in detail.get("timeline", []):
                    st.write(f"- `{ev['event_type']}` ({ev['actor']}): {ev['detail']}")

            with right:
                st.subheader("Conversation & Human Takeover")
                convs = detail.get("conversations", [])
                if not convs:
                    st.info("No conversation started yet for this shipment.")
                    if st.button("Start AI Outreach Now"):
                        ndr_id = detail["ndr_events"][0]["ndr_id"] if detail["ndr_events"] else None
                        reason = detail["ndr_events"][0]["reason_code"] if detail["ndr_events"] else "CUSTOMER_NOT_REACHABLE"
                        api_post("/api/conversations", {"awb": selected_awb, "ndr_id": ndr_id, "reason_code": reason})
                        st.success("Conversation started!")
                        st.rerun()
                else:
                    conv = convs[0]
                    st.write(
                        f"**ID:** `{conv['id']}` | **State:** `{conv['state']}` | "
                        f"**Outcome:** `{conv['outcome']}` | **Takeover:** `{conv['human_takeover']}`"
                    )
                    btn1, btn2 = st.columns(2)
                    if not conv["human_takeover"]:
                        if btn1.button("Enable Human Takeover", type="primary"):
                            api_post(f"/api/conversations/{conv['id']}/takeover", {"enabled": True})
                            st.rerun()
                    else:
                        if btn1.button("Release Back to AI"):
                            api_post(f"/api/conversations/{conv['id']}/takeover", {"enabled": False})
                            st.rerun()
                    if btn2.button("Send 1 Reminder / Hand to Ops"):
                        rem = api_post(f"/api/conversations/{conv['id']}/reminder")
                        st.info(f"Result: {rem.get('status')}")
                        st.rerun()

                    for m in conv.get("messages", []):
                        badge = "🧑 Customer" if m["role"] == "customer" else ("👨‍💼 Operator" if m["role"] == "operator" else "🤖 AI")
                        st.markdown(f"**{badge}:** {m['content']}")

                    if not conv.get("opted_out"):
                        op_msg = st.text_input("Manual operator reply", key=f"op_{conv['id']}")
                        if st.button("Send Operator Message", key=f"send_{conv['id']}") and op_msg:
                            api_post(f"/api/conversations/{conv['id']}/operator-message", {"message": op_msg})
                            st.success("Operator message sent.")
                            st.rerun()
                    else:
                        st.warning("Customer opted out (STOP); messaging disabled.")
    else:
        st.info("No shipments match your current filters.")

# ── Tab 2: Recent Conversations ───────────────────────────────────────────────
with tab_convs:
    outcome_filter = st.selectbox(
        "Filter outcome",
        ["all", "open", "rescued_reattempt", "rescued_address", "rescued_prepaid", "rto", "opt_out", "closed_politely", "handed_to_ops"],
    )
    convs_data = api_get("/api/conversations", params={"outcome": outcome_filter, "limit": 100})
    c_items = convs_data.get("items", [])
    if c_items:
        cdf = pd.DataFrame(
            [
                {
                    "id": c["id"],
                    "awb": c["awb"],
                    "reason_code": c["reason_code"],
                    "language": c["language"],
                    "state": c["state"],
                    "outcome": c["outcome"],
                    "reminders": c["reminder_count"],
                    "takeover": c["human_takeover"],
                    "cost_inr": c["estimated_cost_inr"],
                }
                for c in c_items
            ]
        )
        st.dataframe(cdf, use_container_width=True)
    else:
        st.info("No conversations yet. Start one from the Customer Chat Simulator or Live Shipments tab.")

# ── Tab 3: Analytics ──────────────────────────────────────────────────────────
with tab_analytics:
    col_a, col_b = st.columns(2)
    with col_a:
        st.subheader("NDR Events by Reason")
        if metrics.get("reason_breakdown"):
            st.bar_chart(pd.Series(metrics["reason_breakdown"]))
    with col_b:
        st.subheader("Shipments by Brand")
        if metrics.get("brand_breakdown"):
            st.bar_chart(pd.Series(metrics["brand_breakdown"]))

    col_c, col_d = st.columns(2)
    with col_c:
        st.subheader("Conversation Languages")
        if metrics.get("language_breakdown"):
            st.bar_chart(pd.Series(metrics["language_breakdown"]))
    with col_d:
        st.subheader("AI vs Human Resolution")
        if metrics.get("resolved_by_breakdown"):
            st.bar_chart(pd.Series(metrics["resolved_by_breakdown"]))

    st.subheader("Conversation Outcomes")
    if metrics.get("outcome_breakdown"):
        st.bar_chart(pd.Series(metrics["outcome_breakdown"]))
    else:
        st.info("Run conversations to populate outcome analytics.")

# ── Tab 4: Audit & Idempotency ────────────────────────────────────────────────
with tab_audit:
    st.subheader("Idempotency Records")
    idem = api_get("/api/idempotency-records").get("items", [])
    if idem:
        st.dataframe(pd.DataFrame(idem), use_container_width=True)
    else:
        st.info("No TMS write-backs recorded yet.")

    st.subheader("PII-Redacted TMS Audit Logs")
    logs = api_get("/api/audit-logs").get("items", [])
    if logs:
        st.dataframe(pd.DataFrame(logs), use_container_width=True)
    else:
        st.info("No TMS audit entries yet.")
