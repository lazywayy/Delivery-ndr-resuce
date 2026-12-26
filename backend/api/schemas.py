"""Pydantic schemas for REST API and evaluation endpoints."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class StartConversationRequest(BaseModel):
    awb: str
    ndr_id: str | None = None
    reason_code: str | None = None
    language: str | None = None


class CustomerMessageRequest(BaseModel):
    message: str = Field(..., min_length=1)


class OperatorMessageRequest(BaseModel):
    message: str = Field(..., min_length=1)


class TakeoverRequest(BaseModel):
    enabled: bool = True


class ManualActionRequest(BaseModel):
    action: str  # reattempt | address_update | prepaid | rto | opt_out
    date: str | None = None
    slot: str | None = None
    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None
    reason: str | None = "operator_rto"


class EvalStartRequest(BaseModel):
    awb: str | None = None
    tms_api_key: str | None = None
    ndr_id: str | None = None
    reason_code: str | None = None
    language: str | None = None
    conversation_id: str | None = None
    # Allow passing an inline synthetic NDR for automated evaluators
    brand: str | None = None
    city: str | None = None
    cod_amount: int | None = None


class EvalMessageRequest(BaseModel):
    message: str | None = None
    text: str | None = None
    content: str | None = None

    def get_text(self) -> str:
        return (self.message or self.text or self.content or "").strip()


class EvalConversationResponse(BaseModel):
    id: str
    conversation_id: str
    awb: str
    reason_code: str
    language: str
    state: str
    outcome: str
    action: str | None = None
    reply: str = ""
    messages: list[dict[str, Any]] = Field(default_factory=list)
    opted_out: bool = False
    human_takeover: bool = False
    reminder_count: int = 0
