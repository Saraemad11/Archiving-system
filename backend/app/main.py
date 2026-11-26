"""Application entry point (modular monolith).

Every module in app/api that exposes `router` (or `routers`) is mounted under
/api/v1 automatically, so modules can be added without touching this file.
"""
from __future__ import annotations

import importlib
import logging
import pkgutil
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

from .config import PROJECT_DIR, settings
from .core.errors import AppError

log = logging.getLogger("eims")
WEB_DIR = PROJECT_DIR / "web"
API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI):
    from .services import scheduler
    if settings.scheduler_enabled:
        scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(
    title="NACDW Enterprise Management & Secure Archive API",
    version="1.0.0",
    openapi_url=f"{API_PREFIX}/openapi.json",
    docs_url=f"{API_PREFIX}/docs",
    redoc_url=None,
    lifespan=lifespan,
)


def _mount_routers() -> None:
    from . import api
    for mod in sorted(pkgutil.iter_modules(api.__path__), key=lambda m: m.name):
        m = importlib.import_module(f"{api.__name__}.{mod.name}")
        for name in ("router", "files_router", "public_router"):
            r = getattr(m, name, None)
            if r is not None:
                app.include_router(r, prefix=API_PREFIX)
        for r in getattr(m, "routers", []) or []:
            app.include_router(r, prefix=API_PREFIX)


_mount_routers()

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    h = resp.headers
    path = request.url.path
    if not path.startswith(f"{API_PREFIX}/docs"):
        h.setdefault("Content-Security-Policy", CSP)
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if settings.secure_cookies:
        h.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    if path.startswith(API_PREFIX):
        h.setdefault("Cache-Control", "no-store")
    return resp


@app.exception_handler(AppError)
async def app_error(_: Request, exc: AppError):
    return JSONResponse({"error": {"code": exc.code, "message": exc.message, "details": exc.details}}, status_code=exc.status)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    details = [{"field": ".".join(str(p) for p in e.get("loc", [])[1:]), "message": e.get("msg")} for e in exc.errors()]
    return JSONResponse({"error": {"code": "validation_error", "message": "بيانات غير صالحة", "details": details}}, status_code=422)


@app.exception_handler(IntegrityError)
async def integrity_error(_: Request, exc: IntegrityError):
    log.warning("integrity error: %s", exc.orig)
    return JSONResponse({"error": {"code": "conflict", "message": "تعارض في البيانات (قيمة مكررة أو مرتبطة بسجل آخر)"}}, status_code=409)


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception):  # pragma: no cover
    log.exception("unhandled error")
    return JSONResponse({"error": {"code": "server_error", "message": "حدث خطأ غير متوقع، تم تسجيله للمراجعة"}}, status_code=500)


# ---------------------------------------------------------------- web app ---
class RevalidatingStatic(StaticFiles):
    """Assets are revalidated on every load (ETag -> 304), so deployments take effect immediately."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


if WEB_DIR.exists():
    app.mount("/assets", RevalidatingStatic(directory=WEB_DIR / "assets"), name="assets")

    @app.get("/verify/{ref}", include_in_schema=False)
    @app.get("/", include_in_schema=False)
    def spa(ref: str | None = None):
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})
