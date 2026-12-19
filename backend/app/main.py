import json
import mimetypes
import os
import sys
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .snapshots import TaskAccess, task_router
from .sessions import SessionLab, session_router
from .impact_api import ImpactAccess, impact_router
from .learning_api import LearningAccess, learning_router

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def create_app(*, task_access: TaskAccess | None = None, sessions: SessionLab | None = None,
               impact: ImpactAccess | None = None, learning: LearningAccess | None = None) -> FastAPI:
    if os.getenv("APP858_ENV") not in {"local", "test"}:
        raise RuntimeError("APP858_ENV must be local or test")
    if os.getenv("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL is not supported during bootstrap")

    app = FastAPI(openapi_url=None)
    if any(x is not None for x in (task_access, sessions, impact, learning)):
        if os.getenv("APP858_ENV") != "test":
            raise RuntimeError("task rehearsal is test-only")
    if learning is not None:
        app.include_router(learning_router(learning))
    if impact is not None:
        app.include_router(impact_router(impact))
    if sessions is not None:
        app.include_router(session_router(sessions))
    if task_access is not None:
        app.include_router(task_router(task_access))

    @app.middleware("http")
    async def trace_request(request: Request, call_next):
        request_id = uuid4().hex
        request.state.request_id = request_id
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            response.headers["Cache-Control"] = "no-store"
            status = response.status_code
            return response
        finally:
            record = {
                "event": "http_request",
                "request_id": request_id,
                "route": getattr(request.scope.get("route"), "path", "unmatched"),
                "status": status,
                "elapsed_ms": round((perf_counter() - start) * 1000, 2),
            }
            print(json.dumps(record), file=sys.stderr, flush=True)

    @app.get("/api/v1/health/live")
    async def live():
        return {"status": "alive"}

    @app.get("/api/v1/health/ready")
    def ready(request: Request):
        if learning is not None and learning.ready() and (impact is None or impact.ready()):
            return {"status": "ready", "service": "learning", "revision": "0004"}
        if learning is None and impact is not None and (revision := impact.revision()):
            return {"status": "ready", "service": "impact", "revision": revision}
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "UNAVAILABLE",
                    "message": "业务依赖尚未接入",
                    "next_action": "retry",
                },
                "request_id": request.state.request_id,
            },
        )

    if (WEB_DIST / "index.html").is_file():
        # 某些 Windows 文件关联会把 .js 识别为 text/plain，浏览器会拒绝加载模块。
        mimetypes.add_type("text/javascript", ".js")
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/")
        async def index():
            return FileResponse(WEB_DIST / "index.html")

        if sessions is not None:
            app.add_api_route("/session-lab", index, methods=["GET"])
        if learning is not None:
            app.add_api_route("/learning-lab", index, methods=["GET"])

    return app
