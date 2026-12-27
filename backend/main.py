"""FastAPI application entrypoint for Dellivery NDR Rescue."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.api.eval_routes import eval_router
from backend.api.routes import router
from backend.config import get_settings, validate_production_settings
from backend.db.database import SessionLocal, init_db
from backend.logging_config import configure_logging
from backend.services.automation import BackgroundWorker

_bg_worker = BackgroundWorker()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    init_db()
    _bg_worker.start()
    try:
        yield
    finally:
        _bg_worker.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    validate_production_settings(settings)

    production = settings.app_env.strip().lower() == "production"

    app = FastAPI(
        title="Dellivery AI NDR Rescue API",
        version="1.1.0",
        description="End-to-end AI-powered COD Non-Delivery Report rescue system.",
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
        lifespan=lifespan,
    )

    origins = settings.allowed_origins_list or ["http://localhost:8501", "http://localhost:8502"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Operator-Key", "X-Operator-Id", "X-TMS-API-Key", "X-Webhook-Secret", "X-Signature"],
    )

    @app.middleware("http")
    async def limit_request_size(request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > settings.max_request_size_bytes:
            return JSONResponse(status_code=413, content={"detail": "Request body too large."})
        return await call_next(request)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str | bool]:
        if production:
            return {"status": "ok"}

        return {
            "status": "ok",
            "environment": settings.app_env,
            "tms_mode": "live" if settings.is_live_tms else "local_sandbox",
            "llm_enabled": settings.is_llm_enabled,
            "llm_provider": settings.llm_provider,
            "ops_auth_enabled": settings.auth_required,
            "background_workers": settings.enable_background_workers,
        }

    app.include_router(router)
    app.include_router(eval_router)
    return app


app = create_app()
