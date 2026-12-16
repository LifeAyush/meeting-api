from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.routes import meetings, summary, transcripts
from app.api.v1.websocket import websocket_endpoint
from app.core import metrics
from app.core.config import cors_allow_origins
from app.core.logging import configure_logging
from app.core.middleware import RequestIDMiddleware
from app.db.session import init_db


def register_routes(app: FastAPI) -> None:
    app.include_router(meetings.router, prefix="/api/v1/meetings", tags=["meetings"])
    app.include_router(transcripts.router, prefix="/api/v1/transcripts", tags=["transcripts"])
    app.include_router(summary.router, prefix="/api/v1/summary", tags=["summary"])
    app.add_api_websocket_route("/ws/meetings/{meeting_id}", websocket_endpoint)

    @app.get("/metrics")
    def get_metrics() -> dict:
        return metrics.snapshot()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}


def register_middlewares(app: FastAPI) -> None:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_allow_origins(),
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    # Added last so it is outermost: the id is set before CORS and routes run.
    app.add_middleware(RequestIDMiddleware)


def create_app() -> FastAPI:
    # Import models so SQLAlchemy metadata is populated before create_all.
    import app.models  # noqa: F401

    configure_logging()
    app = FastAPI(title="Meeting API", version="1.0.0")
    init_db()
    register_routes(app)
    register_middlewares(app)
    return app


app = create_app()
