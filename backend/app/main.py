import json
import mimetypes
import os
import sys
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .snapshots import TaskAccess, task_router
from .sessions import SessionLab, session_router
from .impact_api import ImpactAccess, impact_router
from .admissions_api import DraftAccess, draft_router
from .desk_api import router as desk_router
from .desk import Desk
from .campaign_api import CampaignAccess, campaign_router
from .learning_api import LearningAccess, learning_router

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


def create_app(*, task_access: TaskAccess | None = None, sessions: SessionLab | None = None,
               impact: ImpactAccess | None = None, drafts: DraftAccess | None = None,
               learning: LearningAccess | None = None, campaign: CampaignAccess | None = None,
               desk: Desk | None = None) -> FastAPI:
    isolated = (
        os.getenv("APP858_ENV") == "isolated" and desk is not None
        and desk.origin.startswith("https://127.0.0.1:")
        and desk.engine.get_execution_options().get("delivery_api") is True
        and all(x is None for x in (task_access, sessions, impact, learning, drafts, campaign))
    )
    if os.getenv("APP858_ENV") not in {"local", "test"} and not isolated:
        raise RuntimeError("APP858_ENV must be local or test")
    if os.getenv("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL is not supported during bootstrap")

    app = FastAPI(openapi_url=None)
    if any(x is not None for x in (task_access, sessions, impact, learning, drafts, campaign, desk)):
        if os.getenv("APP858_ENV") != "test" and not isolated:
            raise RuntimeError("task rehearsal is test-only")
    if desk is not None:
        app.include_router(desk_router(desk))

    @app.exception_handler(RequestValidationError)
    async def safe_validation(request: Request, exc: RequestValidationError):
        # A validation error can contain the entire input, including headers and attachments.
        detail = "invalid request"
        if request.url.path.startswith("/api/v1/studio/"):
            detail = "invalid production request"
        elif request.url.path.startswith(("/api/v1/teaching", "/api/v1/exams", "/api/v1/exam-attempts/",
                "/api/v1/sessions/", "/api/v1/answers/", "/api/v1/classes/", "/api/v1/submissions/",
                "/api/v1/grades/", "/api/v1/practices/", "/api/v1/remedial-assignments")):
            detail = "invalid teaching request"
        return JSONResponse({"detail": detail}, status_code=422)

    if campaign is not None:
        app.include_router(campaign_router(campaign))
    if drafts is not None:
        app.include_router(draft_router(drafts))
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
        response = None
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
            try:
                print(json.dumps(record), file=sys.stderr, flush=True)
            except (OSError, ValueError):
                # The business audit is transactional. A broken diagnostic pipe cannot undo it.
                if response is not None:
                    response.headers["X-Diagnostic-Status"] = "degraded"

    @app.get("/api/v1/health/live")
    async def live():
        return {"status": "alive"}

    @app.get("/api/v1/health/ready")
    def ready(request: Request):
        configured = {"desk": desk, "campaign": campaign, "drafts": drafts, "learning": learning, "impact": impact}
        versions = {name: access.revision() for name, access in configured.items() if access is not None}
        if versions and None not in versions.values() and len(set(versions.values())) == 1:
            return {"status": "ready", "service": next(iter(versions)), "revision": next(iter(versions.values()))}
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

        if desk is not None:
            app.add_api_route("/workflow-lab", index, methods=["GET"])
            if desk.academy:
                app.add_api_route("/teaching-lab",index,methods=["GET"])
            if desk.evaluation:
                app.add_api_route("/evaluation-lab",index,methods=["GET"])
            if desk.market:
                app.add_api_route("/reception-lab", index, methods=["GET"])
                app.add_api_route("/results-lab", index, methods=["GET"])
            if desk.sources:
                app.add_api_route("/rights-lab", index, methods=["GET"])
            if desk.studio:
                app.add_api_route("/studio-lab", index, methods=["GET"])
            app.add_api_route("/workbench-lab", index, methods=["GET"])
        if campaign is not None:
            app.add_api_route("/campaign-lab", index, methods=["GET"])
        if sessions is not None:
            app.add_api_route("/session-lab", index, methods=["GET"])
        if learning is not None:
            app.add_api_route("/learning-lab", index, methods=["GET"])

    return app
