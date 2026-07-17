from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

from .config import AppConfig, ConfigStore, constant_time_equal

router = APIRouter(prefix="/admin")


def _logged_in(request: Request) -> bool:
    return bool(request.session.get("admin") is True)


def _csrf(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def _require_csrf(request: Request) -> JSONResponse | None:
    if not constant_time_equal(request.headers.get("x-csrf-token", ""), request.session.get("csrf", "")):
        return JSONResponse({"error": "invalid csrf token"}, status_code=403)
    return None


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    if _logged_in(request):
        return RedirectResponse("/admin", status_code=303)
    return request.app.state.templates.TemplateResponse(request, "login.html", {"error": None})


@router.post("/login", response_model=None)
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    config: AppConfig = request.app.state.config
    if constant_time_equal(username, config.admin.username) and constant_time_equal(password, config.admin.password):
        request.session.clear()
        request.session["admin"] = True
        _csrf(request)
        return RedirectResponse("/admin", status_code=303)
    return request.app.state.templates.TemplateResponse(
        request, "login.html", {"error": "用户名或密码错误"}, status_code=401
    )


@router.post("/logout")
async def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    return RedirectResponse("/admin/login", status_code=303)


@router.get("", response_class=HTMLResponse, response_model=None)
async def dashboard(request: Request):
    if not _logged_in(request):
        return RedirectResponse("/admin/login", status_code=303)
    return request.app.state.templates.TemplateResponse(
        request, "dashboard.html", {"config": request.app.state.config.masked(), "csrf": _csrf(request),
                                    "status": request.app.state.runtime.status()}
    )


@router.get("/api/config")
async def get_config(request: Request) -> JSONResponse:
    if not _logged_in(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return JSONResponse({"config": request.app.state.config.masked(), "csrf": _csrf(request)})


@router.put("/api/config")
async def update_config(request: Request) -> JSONResponse:
    if not _logged_in(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    csrf_error = _require_csrf(request)
    if csrf_error:
        return csrf_error
    try:
        incoming = await request.json()
        current: AppConfig = request.app.state.config
        new_config = ConfigStore.merge_secrets(current, incoming)
        new_config.validate_ready()
        await request.app.state.runtime.restart(new_config)
        await request.app.state.config_store.save(new_config)
        request.app.state.config = new_config
        return JSONResponse({"ok": True, "config": new_config.masked(), "status": request.app.state.runtime.status()})
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@router.get("/api/status", response_model=None)
async def status(request: Request):
    if not _logged_in(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return {"status": request.app.state.runtime.status()}


@router.post("/api/test")
async def test_connection(request: Request) -> JSONResponse:
    if not _logged_in(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    csrf_error = _require_csrf(request)
    if csrf_error:
        return csrf_error
    payload = await request.json()
    result = await request.app.state.test_runner.run(payload)
    return JSONResponse(result, status_code=200 if result.get("ok") else 502)


def add_session_middleware(app: Any, secret: str) -> None:
    app.add_middleware(SessionMiddleware, secret_key=secret, same_site="strict", https_only=False)
