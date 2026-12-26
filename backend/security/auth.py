"""Operator authentication, RBAC helpers, and webhook verification."""

from __future__ import annotations

import hmac
import hashlib
from dataclasses import dataclass

from fastapi import Header, HTTPException, Request

from backend.config import get_settings


@dataclass
class AuthContext:
    operator_id: str
    role: str  # operator | admin | dev_local


def _extract_token(x_operator_key: str | None, authorization: str | None) -> str:
    if x_operator_key:
        return x_operator_key.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def require_operator(
    x_operator_key: str | None = Header(default=None, alias="X-Operator-Key"),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> AuthContext:
    """Authenticate operations dashboard / manual action requests."""
    settings = get_settings()
    op_id = (x_operator_id or "ops-user").strip()[:64]

    if not settings.auth_required:
        return AuthContext(operator_id=op_id, role="dev_local")

    token = _extract_token(x_operator_key, authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Operator authentication required.")

    if settings.admin_api_key and hmac.compare_digest(token, settings.admin_api_key):
        return AuthContext(operator_id=op_id, role="admin")
    if settings.operator_api_key and hmac.compare_digest(token, settings.operator_api_key):
        return AuthContext(operator_id=op_id, role="operator")

    raise HTTPException(status_code=403, detail="Invalid operator credentials.")


def require_admin(
    x_operator_key: str | None = Header(default=None, alias="X-Operator-Key"),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> AuthContext:
    ctx = require_operator(x_operator_key, x_operator_id, authorization)
    settings = get_settings()
    if settings.auth_required and ctx.role != "admin":
        raise HTTPException(status_code=403, detail="Admin role required.")
    return ctx


async def verify_webhook_signature(
    request: Request,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
    x_signature: str | None = Header(default=None, alias="X-Signature"),
) -> None:
    """Verify webhook authentication when WEBHOOK_SECRET is configured."""
    settings = get_settings()
    secret = (settings.webhook_secret or "").strip()
    if not secret:
        return
    if x_webhook_secret and hmac.compare_digest(x_webhook_secret.strip(), secret):
        return
    if x_signature:
        raw = await request.body()
        expected = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        if hmac.compare_digest(x_signature.strip().replace("sha256=", ""), expected):
            return
    raise HTTPException(status_code=401, detail="Invalid webhook signature or secret.")
