from __future__ import annotations

import hashlib
import logging
import threading
import json
import math
import os
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel, Field
from sqlalchemy import select

from ecourse.auth.service import (
    answer_school_auth_challenge, authenticate_school_credential, authenticate_session,
    begin_school_auth, complete_school_auth, create_session,
    refresh_school_auth_challenge, revoke_session,
    school_auth_challenge_image, school_auth_status,
)
from ecourse.config import Settings
from ecourse.course_catalog import CourseCatalog
from ecourse.db import Database
from ecourse.db.models import AppSession, Owner, PlatformConnection, ScheduleState, SyncJob
from ecourse.downloads import MaterialDownloadManager, PreviewError
from ecourse.platforms import PLATFORM_HOME
from ecourse.services import Service, ServiceError
from ecourse.submissions import Submissions, SubmissionError, UNCERTAIN, assignment_url
from ecourse.web.i18n import localized_course_name, normalize_locale, translator


ROOT = Path(__file__).parent
SESSION_COOKIE = "ecourse_session"
PRE_CSRF_COOKIE = "ecourse_pre_csrf"
SCHOOL_AUTH_COOKIE = "ecourse_school_auth"
COURSE_ORDER_COOKIE = "ecourse_course_order"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PLATFORMS = {"elearn", "eeclass"}
SYNC_STATE_LABELS = {
    "queued": "等待中", "running": "同步中", "waiting_user": "等待驗證",
    "succeeded": "成功", "partial": "部分完成", "failed": "失敗", "cancelled": "已取消",
}
# Why a course on the grades page has nothing to show, by SyncScope grade state.
GRADE_SCAN_MESSAGES = {
    "read": "老師還沒公布成績。",
    "empty": "成績頁上還沒有成績。",
    "closed": "學校網站沒有開放這門課的成績頁。",
    "failed": "這次沒有讀到成績頁，下次同步會再試。",
    None: "還沒檢查過成績頁，請按「更新課程」。",
}
COURSE_SECTION_TITLES = {
    "materials": "教材", "assignments": "作業與測驗", "grades": "成績",
    "announcements": "公告", "settings": "課程設定",
}


def _parse_safe_back(raw: str | None) -> tuple[str, str, str] | None:
    if not raw or not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return None
    path = parts.path
    if not path.startswith("/") or path.startswith("//"):
        return None
    if path == "/":
        return ("/", "總覽", "dashboard")
    if path == "/todos":
        kept = [(k, v) for k, v in parse_qsl(parts.query) if k == "course" and v]
        href = f"/todos?{urlencode(kept)}" if kept else "/todos"
        return (href, "待辦", "todos")
    if path == "/courses":
        return ("/courses", "全部課程", "courses")
    if path == "/grades":
        return ("/grades", "成績", "grades")
    segments = [seg for seg in path.split("/") if seg]
    if (
        len(segments) == 3
        and segments[0] == "courses"
        and segments[2] in COURSE_SECTION_TITLES
        and ".." not in segments[1]
    ):
        course_id = quote(unquote(segments[1]), safe="")
        section = segments[2]
        return (f"/courses/{course_id}/{section}", COURSE_SECTION_TITLES[section], "courses")
    return None


def _resolve_detail_back(request: Request, default_active: str) -> tuple[str, str, str]:
    parsed = _parse_safe_back(request.query_params.get("back"))
    if parsed is not None:
        return parsed
    referer = request.headers.get("referer")
    if referer:
        ref = urlsplit(referer)
        same_origin = (not ref.scheme and not ref.netloc) or (
            ref.scheme in {"http", "https"} and ref.netloc == request.url.netloc
        )
        if same_origin:
            ref_target = ref.path + (f"?{ref.query}" if ref.query else "")
            parsed = _parse_safe_back(ref_target)
            if parsed is not None:
                return parsed
    if default_active == "dashboard":
        return ("/", "總覽", "dashboard")
    return ("/todos", "待辦", "todos")


class LoginBody(BaseModel):
    login_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=1024)
    csrf_token: str


class SetupBody(BaseModel):
    csrf_token: str


class CredentialsBody(BaseModel):
    account: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1024)


class MaterialDownloadBody(BaseModel):
    material_ids: list[str] = Field(min_length=1, max_length=50)


class ConnectBody(BaseModel):
    credential_id: str


class PreferenceBody(BaseModel):
    handled: bool | None = None
    muted_until: str | None = None


class HandledBody(BaseModel):
    handled: bool


class CourseSelectionBody(BaseModel):
    source_id: str
    selection_state: str
    expected_version: int = Field(ge=1)


class GradeEditBody(BaseModel):
    key: str | None = Field(default=None, max_length=560)  # 項目代號；null 代表這是新增的項目
    name: str | None = Field(default=None, max_length=100)  # 只有新增的項目需要
    grade: str | None = Field(default=None, max_length=40)  # 留白代表用學校的成績
    weight: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)] | None = None  # 留白代表用學校的比重
    school_grade: str | None = Field(default=None, max_length=1000)  # 使用者改的當時看到的學校成績


class GradeEditsBody(BaseModel):
    items: list[GradeEditBody] = Field(default=[], max_length=200)
    removed: list[str] = Field(default=[], max_length=200)  # 要刪除的自己新增的項目


class ManualEventBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    kind: str = "exam"
    group_id: str | None = None
    source_announcement_id: str | None = None
    source_url: str | None = None
    date_precision: str = "exact"
    starts_at: str | None = None
    event_date: str | None = None




class LanguageBody(BaseModel):
    locale: Literal["zh-Hant", "en"]


class ChallengeBody(BaseModel):
    answer: str = Field(min_length=1, max_length=100)
    request_id: str = Field(min_length=8, max_length=128)


class SlidingLimiter:
    def __init__(self, limit: int, seconds: int):
        self.limit, self.seconds = limit, seconds
        self.events: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()
        self.next_cleanup = 0.0

    def allow(self, key: str) -> bool:
        with self.lock:
            return self._allow(key, time.monotonic())

    def _allow(self, key, now):
        if now >= self.next_cleanup:
            for old in list(self.events):
                if self.events[old][-1] <= now - self.seconds:
                    del self.events[old]
            self.next_cleanup = now + self.seconds
        queue = self.events[key]
        while queue and queue[0] <= now - self.seconds:
            queue.popleft()
        if len(queue) >= self.limit:
            return False
        queue.append(now)
        return True


def _error(request: Request, status: int, code: str, message: str, retryable: bool = False) -> JSONResponse:
    return JSONResponse({"code": code, "message": message, "retryable": retryable, "request_id": request.state.request_id}, status_code=status)


def _data(request: Request, value, status_code: int = 200) -> JSONResponse:
    return JSONResponse({"data": value, "meta": {"request_id": request.state.request_id}}, status_code=status_code)


def _origin(settings) -> str:
    return str(getattr(settings, "base_url", "http://localhost:8765")).rstrip("/")


def _school_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme == "https" and parsed.hostname in {"elearn.nthu.edu.tw", "eeclass.nthu.edu.tw"} and not parsed.username and not parsed.password and parsed.port in {None, 443}:
            return value
    except ValueError:
        pass
    return None


def _taipei(value) -> str:
    if value is None or value == "": return ""
    if isinstance(value, date) and not isinstance(value, datetime): return value.isoformat()
    if isinstance(value, str) and len(value) == 10:
        try: return date.fromisoformat(value).isoformat()
        except ValueError: pass
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None: parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
        return parsed.astimezone(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError): return str(value)


EXP_PROGRESS_K = 2.5
EXP_PROGRESS_DENOM = math.expm1(EXP_PROGRESS_K)


def _exp_progress(value, done: bool = False) -> int:
    """Map linear 0..100 progress through a normalized exponential ease-in curve."""
    if done:
        return 100
    try:
        x = max(0.0, min(1.0, float(value or 0) / 100.0))
    except (TypeError, ValueError):
        return 0
    if x <= 0.0:
        return 0
    if x >= 1.0:
        return 100
    return min(99, max(1, round((math.expm1(EXP_PROGRESS_K * x) / EXP_PROGRESS_DENOM) * 100)))


def _apply_course_order(courses: list[dict], owner_id: str, raw_cookie: str | None) -> list[dict]:
    """Stably reorder courses according to the owner's persisted cookie order."""
    if not raw_cookie:
        return courses
    try:
        payload = json.loads(unquote(raw_cookie))
    except (ValueError, TypeError):
        return courses
    if not isinstance(payload, dict) or payload.get("owner") != str(owner_id):
        return courses
    ids = payload.get("ids")
    if not isinstance(ids, list):
        return courses
    rank: dict[str, int] = {}
    for item_id in ids:
        if isinstance(item_id, str) and item_id not in rank:
            rank[item_id] = len(rank)
    if not rank:
        return courses
    return [
        course for _, course in sorted(
            enumerate(courses),
            key=lambda pair: (
                0 if str(pair[1].get("id")) in rank else 1,
                rank.get(str(pair[1].get("id")), pair[0]),
            ),
        )
    ]


def _static_prefix(directory: Path) -> str:
    # The URL covers the entire bundle, including fonts referenced by relative CSS URLs.
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(directory).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return "/static/" + digest.hexdigest()[:16]


def create_app(settings=None) -> FastAPI:
    settings = settings or Settings.from_env()
    db, service = Database(settings), Service(settings)
    app = FastAPI(title="eCourse", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings, app.state.db, app.state.service = settings, db, service
    app.state.course_catalog = CourseCatalog(Path(settings.data_dir) / "nthu_course_catalog.json")
    app.state.login_limiter = SlidingLimiter(8, 300)
    enforce_limits = settings.demo or bool(os.getenv("ECOURSE_SCHOOL_BUDGET"))
    ip_logins = SlidingLimiter(60, 300) if settings.demo else app.state.login_limiter
    requests = SlidingLimiter(600, 60)
    site_requests = SlidingLimiter(3000, 60)
    previews = SlidingLimiter(24, 60)
    global_logins = SlidingLimiter(90, 300)
    writes = SlidingLimiter(90, 60)
    syncs = SlidingLimiter(3, 60)
    downloads = SlidingLimiter(6, 60)
    app.state.downloads = MaterialDownloadManager(db, settings.secret_dir, Path(settings.runtime_dir) / "downloads", chromium_sandbox=settings.chromium_sandbox)
    app.state.submissions = Submissions(db, app.state.downloads._load_session_state, settings.chromium_sandbox)
    templates = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html", "xml"]))
    templates.globals["platform_home"] = PLATFORM_HOME
    templates.filters["taipei"] = _taipei
    templates.filters["exp_progress"] = _exp_progress
    assets = ROOT / "static"
    static_prefix = _static_prefix(assets)
    templates.globals["demo"] = settings.demo
    templates.globals["static_prefix"] = static_prefix
    files = StaticFiles(directory=assets)
    app.mount(static_prefix, GZipMiddleware(files, minimum_size=1024, compresslevel=3), name="assets")
    app.mount("/static", files, name="static")

    def limited(request, seconds):
        response = _error(request, 429, "rate_limited", "操作過於頻繁，請稍後再試。", True)
        response.headers["Retry-After"] = str(seconds)
        return response

    @app.middleware("http")
    async def security(request: Request, call_next):
        request.state.request_id = request.headers.get("x-request-id", str(uuid.uuid4()))[:128]
        host = request.headers.get("host", "").split(":", 1)[0].lower().rstrip(".")
        allowed = {str(x).lower() for x in getattr(settings, "allowed_hosts", ("localhost", "127.0.0.1"))}
        peer = request.client.host if request.client else "unknown"
        # Demo TCP is private to the reverse proxy, which overwrites X-Demo-IP.
        request.state.ip = request.headers.get("x-demo-ip", peer) if settings.demo else peer
        if host not in allowed:
            response = _error(request, 400, "invalid_host", "此 Host 不在允許清單中。")
        elif enforce_limits and request.url.path not in {"/health/live", "/health/ready"} and (
            not requests.allow(request.state.ip) or not site_requests.allow("all")
        ):
            response = limited(request, 60)
        elif settings.demo and request.url.path.rstrip("/") in {
            "/api/v1/credentials", "/api/v1/settings/credentials", "/api/v1/setup"
        }:
            response = _error(request, 403, "demo_restricted", "展示版不提供更換校務帳號。")
        else:
            response = await call_next(request)
        if request.method == "POST" and request.url.path.rstrip("/").endswith("/submission") and response.status_code >= 400:
            # Correlate failures without logging user-controlled IDs, filenames or URLs.
            reference = secrets.token_hex(6)
            response.headers["X-Submission-Ref"] = reference
            logging.getLogger(__name__).warning("submission rejected status=%d ref=%s", response.status_code, reference)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        # Pinned Nuxt UI cyan/slate palette. Only this generated style is allowed inline.
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'sha256-/k4p4mye6oiWCOwsrpgzBYxA0rDGnMW/2iIB/3LE9nc='; img-src 'self' data: blob:; frame-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        # Scope the PDFium and viewer style permissions to the local reader.
        if request.url.path in {static_prefix + "/pdf-viewer.html", "/static/pdf-viewer.html"}:
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
                "worker-src 'self' blob:; connect-src 'self' blob:; img-src 'self' data: blob:; "
                "font-src 'self' data:; base-uri 'none'; frame-ancestors 'self'; form-action 'none'"
            )
        if request.url.path.startswith(static_prefix + "/") and response.status_code == 200:
            response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        elif request.url.path != "/health/live":
            response.headers["Cache-Control"] = "no-store"
        return response

    def current(request: Request) -> tuple[Owner, AppSession]:
        auth = authenticate_session(db, request.cookies.get(SESSION_COOKIE))
        if auth is None:
            raise HTTPException(401, "authentication_required")
        return auth

    def owner(auth=Depends(current)) -> Owner:
        return auth[0]

    async def require_write(request: Request, auth=Depends(current)):
        supplied = request.headers.get("x-csrf-token")
        if not supplied or not secrets.compare_digest(supplied, auth[1].csrf_token):
            raise HTTPException(403, "csrf_failed")
        if request.headers.get("origin") != _origin(settings):
            raise HTTPException(403, "origin_failed")
        if enforce_limits:
            path = request.url.path.rstrip("/")
            if (not writes.allow(auth[0].id)
                    or (path.endswith(("/sync", "/retry", "/connect")) and not syncs.allow(auth[0].id))
                    or (path.endswith("/preview") and not previews.allow(auth[0].id))
                    or (path.endswith(("/materials/download", "/submission", "/submission-rules")) and not downloads.allow(auth[0].id))):
                raise HTTPException(429, "rate_limited")
        return auth

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        messages = {"authentication_required": "請先登入。", "csrf_failed": "安全驗證已失效，請重新整理後再試。", "origin_failed": "請求來源不受信任。"}
        if exc.status_code == 429:
            return limited(request, 60)
        code = str(exc.detail)
        return _error(request, exc.status_code, code, messages.get(code, "無法完成請求。"))

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, exc: ServiceError):
        name = type(exc).__name__
        mapping = {"NotFoundError": (404, "not_found", "找不到資料。", False), "ConflictError": (409, "conflict", "資料已變更，請重新整理。", False), "ValidationError": (422, "validation_error", str(exc), False), "GoneError": (410, "challenge_expired", "登入挑戰已失效，請重新連接。", False), "ServiceUnavailableError": (503, "worker_unavailable", "背景 worker 暫時無法連線。", True)}
        if name in mapping:
            status, code, message, retryable = mapping[name]
            return _error(request, status, code, message, retryable)
        return _error(request, 500, "service_error", "服務暫時無法完成請求。", True)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, _exc: Exception):
        return _error(request, 500, "internal_error", "伺服器暫時無法完成請求。", True)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, _exc: RequestValidationError):
        return _error(request, 422, "validation_error", "請檢查輸入欄位。")

    @app.get("/health/live")
    def live(): return {"status": "ok"}

    @app.get("/health/ready")
    def ready(request: Request):
        try:
            okay = bool(db.ready())
        except Exception:
            okay = False
        return JSONResponse({"status": "ok" if okay else "failed"}, status_code=200 if okay else 503)

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        csrf = secrets.token_urlsafe(32)
        response = HTMLResponse(templates.get_template("login.html").render(csrf_token=csrf, initialized=_ready(db)))
        response.set_cookie(PRE_CSRF_COOKIE, csrf, httponly=True, samesite="lax", secure=_origin(settings).startswith("https://"), max_age=600)
        return response

    @app.post("/api/v1/auth/login")
    def login(request: Request, body: LoginBody):
        supplied = request.headers.get("x-csrf-token", "")
        if request.headers.get("origin") != _origin(settings) or not supplied or not secrets.compare_digest(supplied, body.csrf_token):
            return _error(request, 403, "csrf_failed", "安全驗證已失效，請重新整理後再試。")
        if (not ip_logins.allow(f"ip:{request.state.ip}")
                or not app.state.login_limiter.allow(f"account:{body.login_name.strip().casefold()}")
                or (enforce_limits and not global_logins.allow("all"))):
            return limited(request, 300)
        device_label = request.headers.get("user-agent", "瀏覽器")[:120]
        found = authenticate_school_credential(settings, body.login_name, body.password)
        if found is not None:
            raw, session = create_session(db, found.id, device_label)
            response = _data(request, {"signed_in": True})
            response.set_cookie(SESSION_COOKIE, raw, httponly=True, samesite="lax", secure=_origin(settings).startswith("https://"), max_age=30 * 86400, path="/")
            response.delete_cookie(PRE_CSRF_COOKIE)
            return response
        try:
            result = begin_school_auth(settings, body.login_name, body.password, device_label=device_label)
        except ValueError:
            return _error(request, 401, "invalid_credentials", "登入資料不正確。")
        exchange = result.pop("exchange_token")
        response = _data(request, result, 202)
        response.set_cookie(SCHOOL_AUTH_COOKIE, exchange, httponly=True, samesite="lax", secure=_origin(settings).startswith("https://"), max_age=600, path="/api/v1/auth/school")
        return response

    @app.post("/api/v1/setup")
    def setup(request: Request, body: SetupBody):
        supplied = request.headers.get("x-csrf-token", "")
        local_host = urlsplit(settings.base_url).hostname in {"localhost", "127.0.0.1", "::1"}
        # A cross-origin page cannot send this JSON request with a custom
        # header without a CORS preflight, which this app does not permit.
        # Do not also require the pre-login cookie: some browsers retain a
        # stale cookie while serving a freshly rendered first-run page.
        if request.headers.get("origin") != _origin(settings) or not supplied or not secrets.compare_digest(supplied, body.csrf_token):
            return _error(request, 403, "csrf_failed", "安全驗證已失效，請重新整理後再試。")
        if settings.environment != "local" or (not local_host and not getattr(settings, "allow_insecure_http", False)):
            return _error(request, 403, "setup_not_allowed", "此部署不允許透過網頁初始化。")
        if _ready(db):
            return _error(request, 409, "already_initialized", "系統已完成初始化。")
        try:
            # This calls the same locked bootstrap routine as the CLI without
            # exposing any command or secret material to the browser.
            from ecourse.cli import initialize
            initialize(settings)
        except (OSError, ValueError) as error:
            return _error(request, 500, "setup_failed", str(error), True)
        return _data(request, {"initialized": True}, 201)

    def school_exchange(request: Request, *, write: bool = False) -> str:
        origin_ok = request.headers.get("origin") == _origin(settings)
        referer = request.headers.get("referer", "")
        referer_ok = not write and referer.startswith(_origin(settings) + "/")
        if not origin_ok and not referer_ok:
            raise HTTPException(403, "origin_failed")
        if write:
            cookie = request.cookies.get(PRE_CSRF_COOKIE, "")
            supplied = request.headers.get("x-csrf-token", "")
            if not cookie or not supplied or not secrets.compare_digest(cookie, supplied):
                raise HTTPException(403, "csrf_failed")
        token = request.cookies.get(SCHOOL_AUTH_COOKIE, "")
        if not token:
            raise HTTPException(401, "authentication_required")
        return token

    @app.get("/api/v1/auth/school/status")
    def school_status(request: Request):
        return _data(request, school_auth_status(settings, school_exchange(request)))

    @app.get("/api/v1/auth/school/challenge-image")
    async def school_challenge_image(request: Request):
        image = await school_auth_challenge_image(settings, school_exchange(request))
        return Response(image, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/auth/school/challenge-answer")
    async def school_challenge_answer(body: ChallengeBody, request: Request):
        return _data(request, await answer_school_auth_challenge(settings, school_exchange(request, write=True), body.answer, body.request_id), 202)

    @app.post("/api/v1/auth/school/challenge-refresh")
    async def school_challenge_refresh(request: Request):
        return _data(request, await refresh_school_auth_challenge(settings, school_exchange(request, write=True)), 202)

    @app.post("/api/v1/auth/school/complete")
    def school_complete(request: Request):
        raw, session = complete_school_auth(settings, school_exchange(request, write=True))
        response = _data(request, {"signed_in": True})
        response.set_cookie(SESSION_COOKIE, raw, httponly=True, samesite="lax", secure=_origin(settings).startswith("https://"), max_age=30 * 86400, path="/")
        response.delete_cookie(SCHOOL_AUTH_COOKIE, path="/api/v1/auth/school")
        response.delete_cookie(PRE_CSRF_COOKIE)
        return response

    @app.post("/api/v1/auth/logout")
    def logout(request: Request, auth=Depends(require_write)):
        revoke_session(db, auth[1].id, auth[0].id)
        response = _data(request, {"signed_out": True})
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @app.delete("/api/v1/auth/account")
    def delete_account(request: Request, auth=Depends(require_write)):
        owner_id = auth[0].id
        result = service.delete_account(owner_id)
        app.state.downloads.purge_owner(owner_id)
        response = _data(request, result)
        response.delete_cookie(SESSION_COOKIE, path="/")
        response.delete_cookie(COURSE_ORDER_COOKIE, path="/")
        return response

    @app.get("/api/v1/auth/me")
    def me(request: Request, auth=Depends(current)):
        return _data(request, {"id": str(auth[0].id), "login_name": auth[0].login_name, "timezone": auth[0].timezone, "locale": normalize_locale(auth[0].locale), "csrf_token": auth[1].csrf_token})

    @app.get("/api/v1/auth/sessions")
    def sessions(request: Request, auth=Depends(current)):
        with db.session() as s:
            rows = s.query(AppSession).filter(AppSession.owner_id == auth[0].id, AppSession.revoked_at.is_(None)).all()
            data = [{"id": str(x.id), "device_label": x.device_label, "created_at": str(x.created_at), "last_used_at": str(x.last_used_at), "expires_at": str(x.expires_at), "current": x.id == auth[1].id} for x in rows]
        return _data(request, data)

    @app.delete("/api/v1/auth/sessions/{session_id}")
    def delete_session(session_id: str, request: Request, auth=Depends(require_write)):
        if not revoke_session(db, session_id, auth[0].id):
            raise HTTPException(404, "not_found")
        return _data(request, {"revoked": True})

    def get_api(name):
        async def endpoint(request: Request, user=Depends(owner)):
            return _data(request, getattr(service, name)(user.id))
        return endpoint

    app.add_api_route("/api/v1/dashboard", get_api("dashboard"), methods=["GET"])
    app.add_api_route("/api/v1/connections", get_api("list_connections"), methods=["GET"])
    app.add_api_route("/api/v1/courses", get_api("list_courses"), methods=["GET"])
    app.add_api_route("/api/v1/manual-events", get_api("list_manual_events"), methods=["GET"])
    app.add_api_route("/api/v1/system/status", get_api("system_status"), methods=["GET"])

    @app.get("/api/v1/courses/{item_id}")
    def course(item_id: str, request: Request, user=Depends(owner)): return _data(request, service.get_course_workspace(user.id, item_id))

    @app.get("/api/v1/courses/{course_id}/materials")
    def course_materials(course_id: str, request: Request, user=Depends(owner)):
        return _data(request, service.list_course_materials(user.id, course_id))

    @app.post("/api/v1/courses/{course_id}/materials/{material_id}/preview")
    async def preview_material(course_id: str, material_id: str, request: Request, auth=Depends(require_write)):
        try:
            file = await app.state.downloads.preview(auth[0].id, course_id, material_id)
        except LookupError:
            return _error(request, 404, "not_found", "找不到這份教材。")
        except PreviewError as exc:
            return _error(request, exc.status, exc.code, str(exc), exc.status == 503)
        return Response(file.content, media_type=file.content_type, headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(file.filename, safe='')}",
        })

    @app.post("/api/v1/courses/{course_id}/materials/download")
    async def download_course_materials(course_id: str, body: MaterialDownloadBody, request: Request, auth=Depends(require_write)):
        try:
            job = app.state.downloads.start_job(auth[0].id, course_id, body.material_ids)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        return _data(request, job.to_dict(), 202)

    @app.get("/api/v1/downloads/{job_id}")
    def download_status(job_id: str, request: Request, user=Depends(owner)):
        job = app.state.downloads.get_job(user.id, job_id)
        if not job:
            raise HTTPException(404, "找不到下載工作。")
        return _data(request, job.to_dict())

    @app.get("/api/v1/downloads/{job_id}/file")
    def download_file(job_id: str, request: Request, user=Depends(owner)):
        job = app.state.downloads.get_job(user.id, job_id)
        if not job or job.status != "succeeded" or not job.file_path or not job.file_path.exists():
            raise HTTPException(404, "下載檔案不存在或已過期。")
        filename = job.filename or "materials.zip"
        ascii_fallback = "".join(ch if 32 <= ord(ch) < 127 and ch not in {'"', "\\"} else "_" for ch in filename) or "materials"
        headers = {
            "Content-Disposition": f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quote(filename)}',
            "Cache-Control": "no-store",
        }
        return FileResponse(path=job.file_path, media_type=job.media_type, headers=headers)

    @app.put("/api/v1/courses/{course_id}/selection")
    def course_selection(course_id: str, body: CourseSelectionBody, request: Request, auth=Depends(require_write)):
        if body.selection_state not in {"selected", "disabled", "pending", "none"}: raise HTTPException(422, "validation_error")
        return _data(request, service.set_course_selection(auth[0].id, course_id, body.source_id, body.selection_state, body.expected_version))

    @app.put("/api/v1/courses/{course_id}/grade-edits")
    def grade_edits(course_id: str, body: GradeEditsBody, request: Request, auth=Depends(require_write)):
        items = []  # 每一項轉成字典，service 不需要認識 pydantic
        for item in body.items:
            items.append(item.model_dump())
        return _data(request, service.save_grade_edits(auth[0].id, course_id, items, body.removed))

    @app.get("/api/v1/items")
    def items(request: Request, user=Depends(owner)):
        allowed = {"type", "course", "platform", "status", "from", "to", "q", "cursor"}
        return _data(request, service.list_items(user.id, {k: v for k, v in request.query_params.items() if k in allowed}))

    @app.get("/api/v1/items/{item_id}")
    def item(item_id: str, request: Request, user=Depends(owner)): return _data(request, service.get_item(user.id, item_id))

    @app.post("/api/v1/items/{item_id}/submission-rules")
    async def submission_rules(item_id: str, request: Request, auth=Depends(require_write)):
        try:
            result = await app.state.submissions.send(auth[0].id, item_id, request, rules_only=True)
        except SubmissionError as exc:
            return _error(request, 409, "submission_rules_unavailable", str(exc), retryable=exc.retryable)
        return _data(request, result)

    @app.post("/api/v1/items/{item_id}/submission")
    async def submit_assignment(item_id: str, request: Request, auth=Depends(require_write)):
        try:
            result = await app.state.submissions.send(auth[0].id, item_id, request)
        except SubmissionError as exc:
            return _error(request, 409, "submission_not_confirmed", str(exc), retryable=exc.retryable)
        except Exception:
            return _error(request, 502, "submission_unverified", UNCERTAIN)
        return _data(request, result)

    @app.put("/api/v1/items/{item_id}/preference")
    def preference(item_id: str, body: PreferenceBody, request: Request, auth=Depends(require_write)):
        return _data(request, service.set_item_preference(auth[0].id, item_id, handled=body.handled, muted_until=body.muted_until))

    @app.get("/api/v1/announcements")
    def announcements(request: Request, user=Depends(owner)): return _data(request, service.list_announcements(user.id))

    @app.get("/api/v1/announcements/{item_id}")
    def announcement(item_id: str, request: Request, user=Depends(owner)): return _data(request, service.get_announcement(user.id, item_id))


    @app.post("/api/v1/manual-events")
    def create_event(body: ManualEventBody, request: Request, auth=Depends(require_write)): return _data(request, service.create_manual_event(auth[0].id, body.model_dump()), 201)

    @app.get("/api/v1/manual-events/{event_id}")
    def get_event(event_id: str, request: Request, user=Depends(owner)): return _data(request, service.get_manual_event(user.id, event_id))

    @app.patch("/api/v1/manual-events/{event_id}")
    def update_event(event_id: str, body: ManualEventBody, request: Request, auth=Depends(require_write)): return _data(request, service.update_manual_event(auth[0].id, event_id, **body.model_dump(exclude_unset=True)))

    @app.delete("/api/v1/manual-events/{event_id}")
    def delete_event(event_id: str, request: Request, auth=Depends(require_write)): return _data(request, service.delete_manual_event(auth[0].id, event_id))

    @app.put("/api/v1/manual-events/{event_id}/preference")
    def manual_preference(event_id: str, body: HandledBody, request: Request, auth=Depends(require_write)):
        return _data(request, service.set_manual_event_preference(auth[0].id, event_id, handled=body.handled))

    @app.post("/api/v1/credentials")
    def credentials(body: CredentialsBody, request: Request, auth=Depends(require_write)):
        result = service.save_credentials(auth[0].id, body.account, body.password)
        return _data(request, result, 201)

    @app.put("/api/v1/settings/credentials")
    def replace_credentials(body: CredentialsBody, request: Request, auth=Depends(require_write)):
        return _data(request, service.replace_credentials_and_reconnect(auth[0].id, body.account, body.password), 202)

    @app.post("/api/v1/connections/{platform}/connect")
    def connect(platform: str, body: ConnectBody, request: Request, auth=Depends(require_write)):
        if platform not in PLATFORMS: raise HTTPException(404, "not_found")
        return _data(request, service.connect(auth[0].id, platform, body.credential_id), 202)

    @app.get("/api/v1/login-attempts/{attempt_id}")
    def login_attempt(attempt_id: str, request: Request, user=Depends(owner)):
        return _data(request, service.get_login_attempt(user.id, attempt_id))

    @app.get("/api/v1/login-attempts/{attempt_id}/challenge-image")
    async def challenge_image(attempt_id: str, request: Request, user=Depends(owner)):
        image = await service.get_challenge_image(user.id, attempt_id)
        return Response(image, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/login-attempts/{attempt_id}/answer")
    async def challenge_answer(attempt_id: str, body: ChallengeBody, request: Request, auth=Depends(require_write)):
        return _data(request, await service.submit_challenge(auth[0].id, attempt_id, body.answer, body.request_id), 202)

    @app.post("/api/v1/login-attempts/{attempt_id}/refresh")
    async def refresh_challenge(attempt_id: str, request: Request, auth=Depends(require_write)):
        return _data(request, await service.refresh_challenge(auth[0].id, attempt_id), 202)

    @app.post("/api/v1/connections/{platform}/retry")
    def retry_connection(platform: str, request: Request, auth=Depends(require_write)):
        if platform not in PLATFORMS: raise HTTPException(404, "not_found")
        return _data(request, service.retry_connection(auth[0].id, platform), 202)

    @app.delete("/api/v1/connections/{platform}")
    def disconnect(platform: str, request: Request, auth=Depends(require_write)):
        if platform not in PLATFORMS: raise HTTPException(404, "not_found")
        return _data(request, service.disconnect(auth[0].id, platform))

    @app.post("/api/v1/sync")
    def sync(request: Request, auth=Depends(require_write)):
        return _data(request, service.enqueue_sync(auth[0].id), 202)

    @app.get("/api/v1/sync/jobs/{job_id}")
    def sync_job(job_id: str, request: Request, user=Depends(owner)): return _data(request, service.get_sync_job(user.id, job_id))

    @app.get("/api/v1/initial-sync")
    def initial_sync(request: Request, user=Depends(owner)): return _data(request, service.initial_sync_status(user.id))

    @app.post("/api/v1/tutorial/complete")
    def tutorial_complete(request: Request, auth=Depends(require_write)):
        return _data(request, service.complete_tutorial(auth[0].id))

    @app.put("/api/v1/settings/language")
    def language(body: LanguageBody, request: Request, auth=Depends(require_write)):
        return _data(request, service.update_locale(auth[0].id, body.locale))

    def render(request: Request, template: str, *, title: str, active: str, data, auth) -> HTMLResponse:
        locale = normalize_locale(auth[0].locale)
        t = translator(locale)
        partial = request.headers.get("X-eCourse-View") == "main"
        first_run = None if partial else service.initial_sync_status(auth[0].id)
        return HTMLResponse(templates.get_template(template).render(
            title=t(title), active=active, data=data, user=auth[0], first_run=first_run, partial=partial,
            csrf_token=auth[1].csrf_token, locale=locale, t=t,
            course_name=lambda name, code=None: localized_course_name(name, locale, code),
            course_info=lambda code: app.state.course_catalog.describe(code, locale),
        ))

    def page(template: str, title: str, active: str, load, *, pass_request: bool = False):
        def endpoint(request: Request):
            auth = authenticate_session(db, request.cookies.get(SESSION_COOKIE))
            if auth is None: return RedirectResponse("/login", 303)
            data = load(auth[0].id, request) if pass_request else load(auth[0].id)
            return render(request, template, title=title, active=active, data=data, auth=auth)
        return endpoint

    def todo_data(owner_id, request: Request | None = None):
        synced = service.list_items(owner_id, {"limit": 0})
        completed_states = {"submitted", "graded", "completed", "passed"}
        zone = ZoneInfo("Asia/Taipei")
        now = datetime.now(zone)

        def past_due(item) -> bool:
            raw = item.get("due_at") or (item.get("closes_at") if item.get("kind") == "quiz" else None)
            try:
                if raw:
                    moment = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    return (moment if moment.tzinfo else moment.replace(tzinfo=zone)) < now
                if item.get("due_date"):
                    return date.fromisoformat(str(item["due_date"])) < now.date()
            except ValueError:
                pass
            return False

        for item in synced:
            item["display_at"] = item.get("due_at") or (item.get("closes_at") if item.get("kind") == "quiz" else None) or item.get("due_date")
            item["submitted"] = item.get("remote_status") in completed_states
            if item["submitted"]:
                item["submission_state"] = "submitted"
            elif item.get("remote_status") in {"not_submitted", "draft"}:
                # An unsubmitted item whose deadline has passed is overdue.
                item["submission_state"] = "overdue" if past_due(item) else "unsubmitted"
            else:
                item["submission_state"] = "unknown"
        manual = [{**item, "manual": True, "handled": bool(item.get("handled_at")), "due_at": item.get("starts_at")} for item in service.list_manual_events(owner_id)]
        for item in manual: item["display_at"] = item.get("starts_at") or item.get("event_date")
        courses = service.list_courses(owner_id)
        all_items = synced + manual
        requested_course = (request.query_params.get("course") or "") if request is not None else ""
        has_deep_link = bool(
            request is not None and (
                requested_course
                or request.query_params.get("item")
                or request.query_params.get("manual")
            )
        )
        valid_course_ids = {str(c.get("id")) for c in courses if c.get("id") is not None}
        initial_course = requested_course if requested_course in valid_course_ids else ""
        initial_status = "" if has_deep_link else "open"
        open_states = {"unknown", "manual", "unsubmitted"}
        visible = 0
        for item in all_items:
            item_status = "manual" if item.get("manual") else item.get("submission_state", "unknown")
            item_course = str(item.get("course_id") or item.get("group_id") or "")
            matches = (
                (not initial_status or (item_status in open_states if initial_status == "open" else item_status == initial_status))
                and (not initial_course or item_course == initial_course)
            )
            item["initial_hidden"] = not matches
            item["initial_first_visible"] = matches and visible == 0
            if matches:
                visible += 1
        initial_filter_empty = bool(all_items) and visible == 0
        return {
            "items": all_items,
            "courses": courses,
            "initial_course": initial_course,
            "initial_status": initial_status,
            "initial_filter_empty": initial_filter_empty,
        }

    def courses_data(owner_id, request: Request):
        courses = _apply_course_order(service.list_courses(owner_id), owner_id, request.cookies.get(COURSE_ORDER_COOKIE))
        return {"courses": courses}

    def grades_data(owner_id, request: Request):
        courses = _apply_course_order(service.list_grades(owner_id), owner_id, request.cookies.get(COURSE_ORDER_COOKIE))
        graded = []  # 已經有成績的課程
        waiting = []  # 還沒有成績的課程
        has_summary = False  # 有沒有任何一門課畫得出總分進度條
        for course in courses:
            has_content = False  # 有沒有值得列在上面的內容：分數、比重，或自己新增的項目
            weighted = False  # 有沒有任何一項有比重
            scored = False  # 有比重的項目裡，有沒有任何一項已經有分數
            for row in course["rows"]:
                if row["grade_text"] or row["weight"] or row["added"]:
                    has_content = True
                if row["weight"]:
                    weighted = True
                    if row["grade_text"]:
                        scored = True
            course["no_scores_yet"] = weighted and not scored
            if has_content:
                # 這次沒看到成績頁，但還留著以前從成績頁抓到的成績，要提醒使用者可能過期。
                course["stale"] = False
                for row in course["rows"]:
                    if not row["from_coursework"] and not row["added"] and course["scan_state"] in {"failed", "closed", "empty"}:
                        course["stale"] = True
                graded.append(course)
            else:
                course["scan_message"] = GRADE_SCAN_MESSAGES.get(course["scan_state"], GRADE_SCAN_MESSAGES[None])
                waiting.append(course)
            if course["summary"]:
                has_summary = True
        return {"graded": graded, "waiting": waiting, "has_summary": has_summary}

    def dashboard_data(owner_id):
        value = service.dashboard(owner_id)
        labels = {"not_connected": "尚未連接", "authenticating": "正在登入，自動辨識驗證碼中", "challenge_required": "自動辨識未完成，請輸入驗證碼", "connected": "已登入", "credentials_invalid": "帳密不正確", "temporarily_unavailable": "平台暫時無法使用", "expired": "登入已過期", "partial": "部分完成"}
        for connection in value.get("connections", []):
            connection["auth_label"] = labels.get(connection.get("auth_state"), "狀態未知")
            connection["last_attempt_label"] = SYNC_STATE_LABELS.get(connection.get("last_attempt_state"), "尚無記錄")
        rows = todo_data(owner_id)["items"]
        zone, now = ZoneInfo("Asia/Taipei"), datetime.now(ZoneInfo("Asia/Taipei"))
        today, week_end = now.date(), now.date() + timedelta(days=7)
        counts = {"today": 0, "next_seven_days": 0, "overdue": 0, "needs_confirmation": 0}
        upcoming = []
        for item in rows:
            if item.get("remote_status") in {"submitted", "graded", "completed", "passed"}: continue
            if item.get("date_precision") == "unknown": counts["needs_confirmation"] += 1; continue
            raw = item.get("starts_at") or item.get("due_at") or (item.get("closes_at") if item.get("kind") == "quiz" else None)
            if raw:
                moment = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if moment.tzinfo is None: moment = moment.replace(tzinfo=zone)
                local_date, expired = moment.astimezone(zone).date(), moment < now
            elif item.get("event_date") or item.get("due_date"):
                local_date = date.fromisoformat(item.get("event_date") or item.get("due_date")); expired = local_date < today
            else:
                counts["needs_confirmation"] += 1; continue
            if expired: counts["overdue"] += 1
            if local_date == today: counts["today"] += 1
            if today <= local_date < week_end: counts["next_seven_days"] += 1; upcoming.append(item)
        value["counts"].update(counts)
        value["upcoming"] = upcoming[:8]
        value["announcements"] = service.list_announcements(owner_id)[:5]
        return value

    def connection_data(owner_id):
        existing = {row["platform"]: row for row in service.list_connections(owner_id)}
        credentials = service.list_credentials(owner_id)
        credential_id = credentials[0]["id"] if credentials else None
        labels = {"not_connected": "尚未連接", "authenticating": "正在登入，自動辨識驗證碼中", "challenge_required": "自動辨識未完成，請輸入驗證碼", "connected": "已登入", "credentials_invalid": "帳密不正確", "temporarily_unavailable": "平台暫時無法使用", "expired": "登入已過期", "partial": "部分完成"}
        rows = []
        for platform in ("elearn", "eeclass"):
            item = {"platform": platform, "auth_state": "not_connected", **existing.get(platform, {})}
            item["auth_label"] = labels.get(item["auth_state"], "狀態未知")
            item["last_attempt_label"] = SYNC_STATE_LABELS.get(item.get("last_attempt_state"), "尚無記錄")
            item["connect_credential_id"] = credential_id
            rows.append(item)
        return {"connections": rows, "credential_hint": credentials[0].get("account_hint") if credentials else None}

    def status_data(owner_id):
        value = service.system_status(owner_id)
        value["database"] = {"ready": "正常", "not_ready": "尚未就緒"}.get(value.get("database"), "狀態未知")
        value["worker"] = {"healthy": "背景同步正常", "stopped": "背景同步停止"}.get(value.get("worker"), "狀態未知")
        with db.session() as session:
            rows = []
            for connection in session.scalars(select(PlatformConnection).where(PlatformConnection.owner_id == owner_id).order_by(PlatformConnection.platform)).all():
                job = session.scalars(select(SyncJob).where(SyncJob.owner_id == owner_id, SyncJob.connection_id == connection.id).order_by(SyncJob.scheduled_at.desc()).limit(1)).first()
                cursor = session.scalar(select(ScheduleState).where(ScheduleState.owner_id == owner_id, ScheduleState.schedule_key == f"sync:{connection.id}"))
                rows.append({"platform": connection.platform, "auth_state": connection.auth_state, "last_success_at": connection.last_success_at, "error_code": connection.error_code, "job_state": job.state if job else None, "job_label": SYNC_STATE_LABELS.get(job.state, "尚無工作") if job else "尚無工作", "job_error": job.error_code if job else None, "last_attempt_at": (job.finished_at or job.started_at) if job else None, "next_sync_at": cursor.next_run_at if cursor else None})
            value["platforms"] = rows
        return value

    app.add_api_route("/", page("dashboard.html", "總覽", "dashboard", dashboard_data), methods=["GET"])
    app.add_api_route("/todos", page("todos.html", "待辦", "todos", todo_data, pass_request=True), methods=["GET"])
    app.add_api_route("/courses", page("courses.html", "課程", "courses", courses_data, pass_request=True), methods=["GET"])
    app.add_api_route("/grades", page("grades.html", "成績", "grades", grades_data, pass_request=True), methods=["GET"])
    app.add_api_route("/settings/connections", page("connections.html", "連接設定", "settings", connection_data), methods=["GET"])
    app.add_api_route("/settings/appearance", page("appearance.html", "外觀設定", "settings", lambda oid: {}), methods=["GET"])
    app.add_api_route("/status", page("status.html", "系統狀態", "settings", status_data), methods=["GET"])
    @app.get("/courses/{course_id}", response_class=HTMLResponse)
    def course_page(course_id: str, request: Request):
        auth = authenticate_session(db, request.cookies.get(SESSION_COOKIE))
        if auth is None: return RedirectResponse("/login", 303)
        data = service.get_course(auth[0].id, course_id)
        section = "settings" if data.get("selection_required") or data.get("disabled") else "materials"
        return RedirectResponse(f"/courses/{course_id}/{section}", 303)

    @app.get("/courses/{course_id}/{section}", response_class=HTMLResponse)
    def course_section_page(course_id: str, section: str, request: Request):
        auth = authenticate_session(db, request.cookies.get(SESSION_COOKIE))
        if auth is None: return RedirectResponse("/login", 303)
        if section not in COURSE_SECTION_TITLES:
            raise HTTPException(status_code=404, detail="找不到課程頁面。")
        data = service.get_course_workspace(auth[0].id, course_id)
        data["section"] = section
        for material in data.get("materials", []):
            material["external_url"] = _school_url(material.get("source_url"))
        for source in data.get("sources", []):
            source["external_url"] = _school_url(source.get("source_url"))
        for announcement in data.get("announcements", []):
            announcement["external_url"] = _school_url(announcement.get("source_url"))
        return render(request, "course_detail.html", title=COURSE_SECTION_TITLES[section], active="courses", data=data, auth=auth)

    @app.get("/items/{item_id}", response_class=HTMLResponse)
    def item_page(item_id: str, request: Request):
        return _detail_page(request, "課務詳情", "todos", lambda oid: service.get_item(oid, item_id))

    @app.get("/manual-events/{event_id}", response_class=HTMLResponse)
    def manual_page(event_id: str, request: Request):
        return _detail_page(request, "手動事件", "todos", lambda oid: service.get_manual_event(oid, event_id))

    @app.get("/announcements/{announcement_id}", response_class=HTMLResponse)
    def announcement_page(announcement_id: str, request: Request):
        return _detail_page(request, "公告", "dashboard", lambda oid: service.get_announcement(oid, announcement_id))

    def _detail_page(request: Request, title: str, active: str, loader):
        auth = authenticate_session(db, request.cookies.get(SESSION_COOKIE))
        if auth is None: return RedirectResponse("/login", 303)
        data = loader(auth[0].id)
        data["external_url"] = _school_url(data.get("source_url"))
        # eeclass reports grading progress in the generic status field.
        if (data.get("platform") == "eeclass" and data.get("kind") == "assignment"
                and data.get("remote_status") in {"submitted", "graded"}
                and data.get("remote_status_text") in {"尚未批改", "待批改", "未批改", "批改中", "已批改", "已評分"}):
            data["grading_status_text"] = data.get("grading_status_text") or data["remote_status_text"]
            data["remote_status_text"] = "已繳交"
        data["can_submit"] = (
            data.get("kind") == "assignment" and not data.get("archived_at")
            and data.get("remote_status") in {"not_submitted", "unknown"}
            and assignment_url(data.get("platform"), data.get("external_url"))
        )
        back_href, back_label, nav_active = _resolve_detail_back(request, active)
        data["back_href"] = back_href
        data["back_label"] = back_label
        return render(request, "detail.html", title=title, active=nav_active, data=data, auth=auth)
    return app


def _ready(db: Database) -> bool:
    try: return bool(db.ready())
    except Exception: return False
