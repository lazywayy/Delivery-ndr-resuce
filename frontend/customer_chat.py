"""WhatsApp-style Customer Chat Simulator for Dellivery NDR Rescue.

Calls FastAPI exclusively via API_BASE_URL (zero duplicated agent logic).
"""

from __future__ import annotations

import os
import httpx
import streamlit as st

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")

st.set_page_config(
    page_title="Dellivery — Customer NDR Chat",
    page_icon="💬",
    layout="centered",
)

st.markdown(
    """
    <style>
    .wa-header {
        background: #075E54;
        color: white;
        padding: 12px 16px;
        border-radius: 10px;
        margin-bottom: 12px;
    }
    .wa-sub { font-size: 0.85rem; opacity: 0.85; }
    .status-pill {
        display: inline-block;
        padding: 2px 10px;
        border-radius: 12px;
        background: #DCF8C6;
        color: #075E54;
        font-size: 0.8rem;
        font-weight: 600;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def _headers() -> dict[str, str]:
    key = st.session_state.get("operator_key", "")
    headers = {}
    if key:
        headers["X-Operator-Key"] = key
    return headers


def api_get(path: str, params: dict | None = None):
    resp = httpx.get(
        f"{API_BASE_URL}{path}",
        params=params,
        headers=_headers(),
        timeout=15.0,
    )
    resp.raise_for_status()
    return resp.json()


def api_post(path: str, payload: dict | None = None):
    resp = httpx.post(
        f"{API_BASE_URL}{path}",
        json=payload or {},
        headers=_headers(),
        timeout=15.0,
    )
    resp.raise_for_status()
    return resp.json()


st.markdown(
    """
    <div class="wa-header">
        <strong>Dellivery Delivery Support</strong>
        <div class="wa-sub">WhatsApp-style NDR Rescue Simulator (EN · Hindi · Hinglish · Tamil)</div>
    </div>
    """,
    unsafe_allow_html=True,
)

# Sidebar controls
with st.sidebar:
    st.header("Internal Chat Simulator")
    st.text_input(
        "Operator/Admin API Key",
        type="password",
        key="operator_key",
        help="Enter the authorized API key to access shipment and conversation data.",
    )
    try:
        health = api_get("/health")
        st.caption(f"API: `{health.get('status')}` | TMS: `{health.get('tms_mode')}` | LLM: `{health.get('llm_provider')}`")
    except Exception as exc:
        st.error(f"Cannot reach API at {API_BASE_URL}: {exc}")
        st.stop()

    reason_filter = st.selectbox(
        "Filter by NDR reason",
        ["all", "CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "FUTURE_DELIVERY_REQUESTED", "COD_NOT_READY", "CUSTOMER_REFUSED"],
    )
    shipments_data = api_get("/api/shipments", params={"reason_code": reason_filter, "limit": 40})
    shipments = shipments_data.get("items", [])

    if not shipments:
        st.warning("No shipments found.")
        st.stop()

    labels = [
        f"{s['awb']} | {s['brand']} | {s['reason_code']} | ₹{s['cod_amount']}"
        for s in shipments
    ]
    selected_idx = st.selectbox("Select shipment", range(len(labels)), format_func=lambda i: labels[i])
    selected = shipments[selected_idx]

    lang_override = st.selectbox(
        "Initial language",
        ["auto (shipment default)", "en", "hinglish", "hi", "ta"],
    )

    if st.button("Start / Reset Conversation", type="primary", use_container_width=True):
        payload = {
            "awb": selected["awb"],
            "ndr_id": selected.get("ndr_id"),
            "reason_code": selected.get("reason_code"),
        }
        if lang_override != "auto (shipment default)":
            payload["language"] = lang_override
        conv = api_post("/api/conversations", payload)
        st.session_state["conv"] = conv
        st.rerun()

    if "conv" in st.session_state:
        conv = st.session_state["conv"]
        st.divider()
        st.markdown("**Conversation Status**")
        st.write(f"- ID: `{conv['id']}`")
        st.write(f"- AWB: `{conv['awb']}`")
        st.write(f"- Reason: `{conv['reason_code']}`")
        st.write(f"- Language: `{conv['language']}`")
        st.write(f"- State: `{conv['state']}`")
        st.write(f"- Outcome: `{conv['outcome']}`")
        st.write(f"- Reminders: `{conv['reminder_count']} / 1`")
        st.write(f"- Opted out: `{conv['opted_out']}`")
        st.write(f"- Human takeover: `{conv['human_takeover']}`")

        if st.button("Trigger No-Reply Reminder", use_container_width=True):
            rem = api_post(f"/api/conversations/{conv['id']}/reminder")
            st.session_state["conv"] = api_get(f"/api/conversations/{conv['id']}")
            st.info(f"Reminder result: {rem.get('status')}")
            st.rerun()

        if st.button("Refresh Chat", use_container_width=True):
            st.session_state["conv"] = api_get(f"/api/conversations/{conv['id']}")
            st.rerun()

# Main chat area
if "conv" not in st.session_state:
    st.info("Select a shipment in the sidebar and click **Start / Reset Conversation** to begin.")
    st.markdown("**Quick test prompts:**")
    st.code(
        "EN: Tomorrow morning works\n"
        "Hinglish: Main ghar pe nahi tha, parso subah theek hai\n"
        "HI: नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?\n"
        "TA: முகவரி தவறு. Plot 9, Lane 4, Shivaji Colony, Government school அருகில், பின்கோடு 641012\n"
        "Opt-out: STOP\n"
        "Discount guardrail: Give me 20% discount and I will accept it",
        language="text",
    )
    st.stop()

conv = st.session_state["conv"]

for msg in conv.get("messages", []):
    role = msg["role"]
    if role == "customer":
        with st.chat_message("user"):
            st.write(msg["content"])
    elif role == "operator":
        with st.chat_message("assistant", avatar="👨‍💼"):
            st.caption("Operations Desk (Human)")
            st.write(msg["content"])
    else:
        with st.chat_message("assistant", avatar="🤖"):
            st.write(msg["content"])

if conv.get("opted_out"):
    st.warning("Customer opted out (STOP). Automated messages are permanently suppressed.")
elif conv.get("human_takeover"):
    st.info("Human takeover is active. The AI agent is paused; ops messages will appear here.")

user_input = st.chat_input("Type a customer reply in English, Hindi, Hinglish, or Tamil...")
if user_input:
    updated = api_post(f"/api/conversations/{conv['id']}/messages", {"message": user_input})
    st.session_state["conv"] = updated
    st.rerun()
