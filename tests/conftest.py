"""Shared test configuration isolated from deployment environment settings."""

import os

import pytest

from backend.config import get_settings

# Apply safe test settings during collection, before application modules are imported.
# The autouse fixture below also restores these values after each test.
os.environ["APP_ENV"] = "development"
os.environ["OPS_AUTH_ENABLED"] = "false"
os.environ["OPERATOR_API_KEY"] = ""
os.environ["ADMIN_API_KEY"] = ""
os.environ["WEBHOOK_SECRET"] = ""



@pytest.fixture(autouse=True)
def isolate_application_settings(monkeypatch):
    """Prevent production .env credentials from leaking into ordinary tests."""
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("OPS_AUTH_ENABLED", "false")
    monkeypatch.setenv("OPERATOR_API_KEY", "")
    monkeypatch.setenv("ADMIN_API_KEY", "")
    monkeypatch.setenv("WEBHOOK_SECRET", "")

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
