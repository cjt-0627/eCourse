"""Separate demo listeners. Only the private Unix socket accepts admin requests."""
import asyncio
import os
import secrets
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import func, select, update

from ecourse.auth.service import IDLE_LIFETIME
from ecourse.config import Settings
from ecourse.db import models as m
from .app import create_app, SlidingLimiter
from .admin_passkeys import Passkeys, digest

ROOT = Path(__file__).parent
TZ = ZoneInfo("Asia/Taipei")


def local_time(value):
    if not value:
        return "—"
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(TZ).strftime("%m/%d %H:%M")


def dashboard(db):
    now = datetime.now(UTC)
    with db.session() as s:
        users = {uid: dict(id=uid, created=created, last=None, sessions=0, courses=0,
                           platforms=[], hint="尚未驗證", job=None)
                 for uid, created in s.execute(select(m.Owner.id, m.Owner.created_at)
                 .where(m.Owner.login_name != "school-owner").order_by(m.Owner.created_at.desc()))}
        if not users:
            return []
        for uid, hint in s.execute(select(m.CredentialSecret.owner_id, m.CredentialSecret.account_hint)
                                   .where(m.CredentialSecret.verified_at.is_not(None))
                                   .order_by(m.CredentialSecret.updated_at)):
            if uid in users:
                users[uid]["hint"] = hint
        for uid, count in s.execute(select(m.CourseGroup.owner_id, func.count()).group_by(m.CourseGroup.owner_id)):
            if uid in users:
                users[uid]["courses"] = count
        session = m.AppSession
        live = (session.revoked_at.is_(None) & (session.expires_at > now)
                & (session.last_used_at > now - IDLE_LIFETIME))
        for uid, last, count in s.execute(select(session.owner_id, func.max(session.last_used_at),
                                                func.count().filter(live)).group_by(session.owner_id)):
            if uid in users:
                users[uid].update(last=last, sessions=count)
        for conn in s.scalars(select(m.PlatformConnection).order_by(m.PlatformConnection.platform)):
            if conn.owner_id in users:
                users[conn.owner_id]["platforms"].append((conn.platform, conn.auth_state, conn.error_code))
        job = m.SyncJob
        latest = select(job.owner_id, job.state, job.error_code,
                        func.row_number().over(partition_by=job.owner_id, order_by=job.scheduled_at.desc()).label("n")).subquery()
        for uid, state, error, _ in s.execute(select(latest).where(latest.c.n == 1)):
            if uid in users:
                users[uid]["job"] = error or state
        return list(users.values())


def admin_app(public, origin, keys):
    rp = urlsplit(origin).hostname
    if not origin.startswith("https://") or not rp:
        raise ValueError("Missing admin HTTPS origin")
    admin = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    limiter = SlidingLimiter(40, 60)
    login_path = "/admin/login"
    cookie = "__Secure-ecourse_admin"
    flow_cookie = "__Secure-ecourse_flow"
    admin.state.keys = keys
    db = public.state.db
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape())
    env.filters["local_time"] = local_time

    @admin.middleware("http")
    async def identity(request: Request, call_next):
        if request.method != "GET" and request.headers.get("origin") != origin:
            return Response(status_code=403)
        session = keys.authenticate(request.cookies.get(cookie, ""))
        if request.url.path in {login_path, "/admin/passkey.js", "/admin/options", "/admin/verify"}:
            if request.method == "POST" and not limiter.allow("passkey"):
                return Response(status_code=429, headers={"Retry-After": "60"})
        elif not session:
            return RedirectResponse(login_path, 303) if request.method == "GET" else Response(status_code=401)
        request.state.admin = session
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @admin.get("/")
    def home():
        return RedirectResponse("/admin", 303)

    @admin.get(login_path)
    def login_page():
        return HTMLResponse(env.get_template("admin_login.html").render())

    @admin.get("/admin/passkey.js")
    def script():
        return Response((ROOT / "templates/admin_passkey.js").read_text(), media_type="text/javascript")

    @admin.post("/admin/options")
    async def options(data: dict):
        code = data.get("invite", "")
        if not isinstance(code, str):
            raise HTTPException(400)
        flow, options_json = keys.options(origin, rp, code)
        response = Response(options_json, media_type="application/json")
        response.set_cookie(flow_cookie, flow, max_age=120, path="/admin", secure=True, httponly=True, samesite="strict")
        return response

    @admin.post("/admin/verify")
    async def verify(request: Request, data: dict):
        raw = keys.complete(request.cookies.get(flow_cookie, ""), data)
        response = Response(status_code=204)
        response.delete_cookie(flow_cookie, path="/admin", secure=True)
        response.set_cookie(cookie, raw, max_age=3600, path="/admin", secure=True, httponly=True, samesite="strict")
        return response

    def check(request, token):
        if not secrets.compare_digest(token.encode(), request.state.admin[1].encode()):
            raise HTTPException(403)

    def render(request, invitation=None):
        users = dashboard(db)
        return HTMLResponse(env.get_template("demo_admin.html").render(
            users=users, csrf=request.state.admin[1], now=local_time(datetime.now(UTC)),
            current=request.state.admin[0], accounts=keys.accounts(), invitation=invitation,
            active=sum(bool(u["sessions"]) for u in users)))

    @admin.get("/admin")
    def index(request: Request):
        return render(request)

    @admin.post("/admin/logout")
    async def logout(request: Request, token: str = Form()):
        check(request, token)
        keys.sessions.pop(digest(request.cookies[cookie]), None)
        response = RedirectResponse(login_path, 303)
        response.delete_cookie(cookie, path="/admin", secure=True)
        return response

    @admin.post("/admin/accounts/{action}")
    async def accounts(request: Request, action: str, token: str = Form(), name: str = Form()):
        check(request, token)
        if action == "invite":
            return render(request, origin + login_path + "#invite=" + keys.invite(name))
        if action != "remove":
            raise HTTPException(404)
        keys.remove(name, request.state.admin[0])
        return RedirectResponse("/admin", 303)

    @admin.post("/admin/users/{uid}/{action}")
    async def manage(request: Request, uid: str, action: str, token: str = Form(), confirm: str = Form("")):
        check(request, token)
        if action not in {"logout", "delete"}:
            raise HTTPException(404)
        if action == "delete" and confirm != uid[:8]:
            raise HTTPException(400, "請輸入正確的使用者編號")
        with db.session() as s:
            if not s.scalar(select(m.Owner.id).where(m.Owner.id == uid, m.Owner.login_name != "school-owner")):
                raise HTTPException(404)
            if action == "logout":
                now = datetime.now(UTC)
                s.execute(update(m.AppSession).where(m.AppSession.owner_id == uid, m.AppSession.revoked_at.is_(None)).values(revoked_at=now))
                s.execute(update(m.SchoolLoginExchange).where(m.SchoolLoginExchange.owner_id == uid).values(expires_at=now))
        if action == "delete":
            public.state.service.delete_account(uid)
        public.state.downloads.purge_owner(uid)
        return RedirectResponse("/admin", 303)

    return admin


async def serve():
    settings = Settings.from_env()
    if not settings.demo or settings.environment != "production" or not settings.base_url.startswith("https://"):
        raise RuntimeError("Demo requires HTTPS and production mode")
    public = create_app(settings)
    private = admin_app(public, os.environ["DEMO_ADMIN_ORIGIN"], Passkeys())
    path = Path("/admin-socket/admin.sock")
    path.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as admin, socket.socket() as web:
        admin.bind(str(path))
        path.chmod(0o600)
        web.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        web.bind(("0.0.0.0", 8765))

        async def dispatch(scope, receive, send):
            # Match the local Unix socket path, never an HTTP host or forwarded header.
            app = private if scope["server"] == (str(path), None) else public
            await app(scope, receive, send)

        config = uvicorn.Config(dispatch, interface="asgi3", lifespan="off", proxy_headers=False,
                                access_log=False, limit_concurrency=128)
        await uvicorn.Server(config).serve(sockets=[web, admin])


if __name__ == "__main__":
    asyncio.run(serve())
