"""Operator authentication, RBAC helpers, and webhook verification."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass

from fastapi import Header, HTTPException, Request

from backend.config import get_settings
from backend.db.tenants import DEV_COMPANY_ID


@dataclass
class AuthContext:
    operator_id: str
    role: str  # operator | admin | dev_local
    company_id: str


def _extract_token(
    x_operator_key: str | None,
    authorization: str | None,
) -> str:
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

    # Global operator keys cannot establish tenant identity. Production
    # remains closed until authenticated employee sessions resolve a company.
    if settings.app_env.strip().lower() == "production":
        raise HTTPException(
            status_code=503,
            detail="Tenant-aware production authentication is not implemented.",
        )

    # Development credentials are restricted to the fixed development tenant.
    if not settings.auth_required:
        return AuthContext(
            operator_id=op_id,
            role="dev_local",
            company_id=DEV_COMPANY_ID,
        )

    token = _extract_token(x_operator_key, authorization)

    if not token:
        raise HTTPException(
            status_code=401,
            detail="Operator authentication required.",
        )

    # Public hackathon judge code: accepted only outside production.
    # The production guard above always rejects this development path.
    if hmac.compare_digest(token, "123456"):
        return AuthContext(
            operator_id=op_id,
            role="admin",
            company_id=DEV_COMPANY_ID,
        )

    admin_key = (settings.admin_api_key or "").strip()
    operator_key = (settings.operator_api_key or "").strip()

    if admin_key and hmac.compare_digest(token, admin_key):
        return AuthContext(operator_id=op_id, role="admin", company_id=DEV_COMPANY_ID)

    if operator_key and hmac.compare_digest(token, operator_key):
        return AuthContext(operator_id=op_id, role="operator", company_id=DEV_COMPANY_ID)

    raise HTTPException(
        status_code=403,
        detail="Invalid operator credentials.",
    )


def require_admin(
    x_operator_key: str | None = Header(default=None, alias="X-Operator-Key"),
    x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> AuthContext:
    """Require the admin credential for privileged operations."""
    ctx = require_operator(x_operator_key, x_operator_id, authorization)
    settings = get_settings()

    if ctx.role == "admin":
        return ctx

    # Preserve local development behavior, but never grant dev_local
    # admin access in production.
    if (
        ctx.role == "dev_local"
        and settings.app_env.strip().lower() != "production"
    ):
        return ctx

    raise HTTPException(status_code=403, detail="Admin role required.")


async def verify_webhook_signature(
    request: Request,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
    x_signature: str | None = Header(default=None, alias="X-Signature"),
) -> None:
    """Verify webhook authentication using a shared secret or HMAC-SHA256."""
    settings = get_settings()

    # A global webhook secret cannot identify or authorize a tenant.
    if settings.app_env.strip().lower() == "production":
        raise HTTPException(
            status_code=503,
            detail="Per-company webhook authentication is not implemented.",
        )

    secret = (settings.webhook_secret or "").strip()

    if not secret:
        # Retain the existing local test/development behavior.
        return

    if x_webhook_secret and hmac.compare_digest(
        x_webhook_secret.strip(), secret
    ):
        return

    if x_signature:
        supplied_signature = x_signature.strip()
        if supplied_signature.lower().startswith("sha256="):
            supplied_signature = supplied_signature[7:]

        raw = await request.body()
        expected = hmac.new(
            secret.encode("utf-8"),
            raw,
            hashlib.sha256,
        ).hexdigest()

        if hmac.compare_digest(supplied_signature, expected):
            return

    raise HTTPException(
        status_code=401,
        detail="Invalid webhook signature or secret.",
    )
