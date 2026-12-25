from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import mimetypes
from pathlib import Path
import re
import time
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlparse, urlunparse
import uuid
import zipfile

from bs4 import BeautifulSoup
from playwright.async_api import Error as BrowserError
from sqlalchemy import select

from .adapters.eeclass_http import (
    EECLASS_HOST,
    EeclassHttp,
    FileTooLarge as EeclassFileTooLarge,
    NeedsBrowser as EeclassNeedsBrowser,
    RateLimited as EeclassRateLimited,
    SessionExpired as EeclassSessionExpired,
    UpstreamTimeout as EeclassUpstreamTimeout,
)
from .adapters.elearn_http import (
    ELEARN_HOST,
    ElearnHttp,
    FileTooLarge as ElearnFileTooLarge,
    NeedsBrowser as ElearnNeedsBrowser,
    SessionExpired as ElearnSessionExpired,
    UpstreamTimeout as ElearnUpstreamTimeout,
)
from .db import Database
from .db import models as m
from .vault import Vault

MAX_SELECTED_MATERIALS = 50
MAX_SINGLE_FILE_BYTES = 100 * 1024 * 1024
MAX_TOTAL_BYTES = 500 * 1024 * 1024
JOB_TTL_SECONDS = 15 * 60
MAX_CONCURRENT_DOWNLOADS = 4

_DOWNLOADABLE_EXTENSIONS = frozenset({
    ".pdf", ".ppt", ".pptx", ".doc", ".docx", ".xls", ".xlsx", ".csv",
    ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz",
    ".txt", ".md", ".rtf", ".odt", ".odp", ".ods",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg",
    ".mp3", ".mp4", ".m4a", ".wav", ".mov", ".webm",
    ".py", ".c", ".cpp", ".h", ".java", ".js", ".ts", ".ipynb", ".m", ".r",
})

_STORED_ZIP_EXTENSIONS = frozenset({
    ".pdf", ".zip", ".rar", ".7z", ".gz", ".tgz", ".pptx", ".docx", ".xlsx",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".mp4", ".m4a", ".mov", ".webm",
})


@dataclass(frozen=True)
class SelectedMaterial:
    id: str
    title: str
    section_title: str | None
    kind: str | None
    source_url: str
    platform: str
    connection_id: str


@dataclass(frozen=True)
class DownloadedFile:
    filename: str
    content: bytes
    content_type: str


@dataclass
class SkippedMaterial:
    id: str
    title: str
    reason: str


@dataclass
class DownloadJob:
    id: str
    owner_id: str
    course_id: str
    course_name: str
    total: int
    status: str = "queued"
    completed: int = 0
    downloaded_count: int = 0
    skipped: list[SkippedMaterial] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    file_path: Path | None = None
    filename: str | None = None
    media_type: str = "application/octet-stream"
    created_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "course_id": self.course_id,
            "status": self.status,
            "total": self.total,
            "completed": self.completed,
            "downloaded_count": self.downloaded_count,
            "skipped": [
                {"id": item.id, "title": item.title, "reason": item.reason}
                for item in self.skipped
            ],
            "error_code": self.error_code,
            "error_message": self.error_message,
            "filename": self.filename,
            "download_url": f"/api/v1/downloads/{self.id}/file" if self.status == "succeeded" and self.file_path else None,
        }


def sanitize_filename(name: str, *, fallback: str = "material") -> str:
    cleaned = unquote(str(name or "")).strip()
    cleaned = cleaned.replace("\x00", "")
    cleaned = re.sub(r'[<>:"/\\|?*\r\n\t]+', "_", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "_")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > 150:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and len(ext) <= 12:
            cleaned = f"{stem[:150 - len(ext) - 1].rstrip(' .')}.{ext}"
        else:
            cleaned = cleaned[:150].rstrip(" .")
    return cleaned or fallback


def parse_content_disposition_filename(header: str) -> str | None:
    if not header:
        return None
    # RFC 5987: filename*=UTF-8''encoded-name
    match = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", header)
    if match:
        candidate = unquote(match.group(1).strip().strip('"'))
        if candidate:
            return candidate
    match = re.search(r'filename\s*=\s*"([^"]+)"', header)
    if match:
        candidate = match.group(1).strip()
        if candidate:
            return candidate
    match = re.search(r"filename\s*=\s*([^;]+)", header)
    if match:
        candidate = match.group(1).strip().strip('"')
        if candidate:
            return candidate
    return None


def _guess_extension(content_type: str) -> str:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if not mime or mime in {"application/octet-stream", "text/html", "application/xhtml+xml"}:
        return ""
    if mime == "application/pdf":
        return ".pdf"
    ext = mimetypes.guess_extension(mime) or ""
    if ext == ".jpe":
        return ".jpg"
    return ext


def resolve_filename(title: str, disposition: str, final_url: str, content_type: str) -> str:
    candidate = parse_content_disposition_filename(disposition)
    if not candidate:
        path_name = unquote(Path(urlparse(final_url).path).name)
        if path_name and "." in path_name and not path_name.lower().endswith((".php", ".html", ".htm")):
            candidate = path_name
    if not candidate:
        candidate = title or "material"
    cleaned = sanitize_filename(candidate, fallback=sanitize_filename(title, fallback="material"))
    if "." not in Path(cleaned).name:
        ext = _guess_extension(content_type)
        if ext:
            cleaned = f"{cleaned}{ext}"
    return cleaned


def deduplicate_filename(name: str, used: set[str]) -> str:
    key = name.lower()
    if key not in used:
        used.add(key)
        return name
    path = Path(name)
    stem, suffix = (path.stem, path.suffix) if path.suffix else (name, "")
    counter = 2
    while True:
        candidate = f"{stem} ({counter}){suffix}"
        if candidate.lower() not in used:
            used.add(candidate.lower())
            return candidate
        counter += 1


def _is_binary_response(content_type: str, disposition: str) -> bool:
    if "attachment" in (disposition or "").lower():
        return True
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if not mime:
        return True
    return mime not in {"text/html", "application/xhtml+xml"}


def _with_query_param(url: str, key: str, value: str) -> str:
    parsed = urlparse(url)
    params = parse_qs(parsed.query, keep_blank_values=True)
    if key not in params:
        params[key] = [value]
    return urlunparse(parsed._replace(query=urlencode(params, doseq=True)))


def extract_elearn_file_urls(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str | None) -> None:
        if not raw:
            return
        target = urljoin(base_url, str(raw))
        parsed = urlparse(target)
        if parsed.scheme != "https" or parsed.hostname != ELEARN_HOST:
            return
        if "/pluginfile.php/" not in parsed.path:
            return
        if target not in seen:
            seen.add(target)
            found.append(target)

    for tag, attr in (("a", "href"), ("iframe", "src"), ("embed", "src"), ("object", "data")):
        for node in soup.find_all(tag):
            add(node.get(attr))
    return found


def extract_eeclass_file_urls(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    found: list[str] = []
    seen: set[str] = set()

    def add(raw: str | None) -> None:
        if not raw:
            return
        target = urljoin(base_url, str(raw))
        parsed = urlparse(target)
        if parsed.scheme != "https" or parsed.hostname != EECLASS_HOST:
            return
        if target not in seen:
            seen.add(target)
            found.append(target)

    # Both ordinary links and rendered download controls can point to PDF viewers.
    for node in soup.select("a[href], [data-download-url], button[data-url], iframe[src], embed[src], object[data], [data-pdf-url], iframe[data-src]"):
        raw = (node.get("data-download-url") or node.get("data-pdf-url") or node.get("data-src")
               or node.get("data-url") or node.get("href") or node.get("src") or node.get("data"))
        if not raw or str(raw).startswith(("#", "javascript:")):
            continue
        target = urljoin(base_url, str(raw))
        parsed = urlparse(target)
        if parsed.scheme != "https" or parsed.hostname != EECLASS_HOST:
            continue
        path = parsed.path.lower()
        params = parse_qs(parsed.query)
        if params.get("file") and (node.name in {"iframe", "embed", "object"} or "viewer" in path):
            add(urljoin(target, params["file"][0]))
            continue
        label = " ".join((node.get_text(" ", strip=True), str(node.get("title", "")), str(node.get("aria-label", ""))))
        explicit = (node.has_attr("download") or node.has_attr("data-download-url") or node.has_attr("data-pdf-url")
                    or node.get("type") == "application/pdf" or re.search(r"下載|下载|\bdownload\b", label, re.I))
        attachment = any(marker in path for marker in ("/sys/read_attach.php", "/media/download", "/download/", "/attach/", "/sysdata/"))
        if explicit or attachment or Path(path).suffix in _DOWNLOADABLE_EXTENSIONS:
            add(target)

    return found


async def rendered_eeclass_links(context, url: str) -> list[str]:
    """Read links added by the document viewer after the initial HTML response."""
    page = await context.new_page()

    async def school_only(route):
        request = route.request
        parsed = urlparse(request.url)
        if (parsed.scheme == "https" and parsed.netloc == EECLASS_HOST
                and request.resource_type not in {"image", "media", "font"}):
            await route.fallback()
        else:
            await route.abort()

    await page.route("**/*", school_only)
    await page.goto(url, wait_until="domcontentloaded", timeout=15000)
    for _ in range(12):
        if urlparse(page.url).netloc != EECLASS_HOST or "/service/oauth" in page.url:
            raise EeclassSessionExpired
        links = extract_eeclass_file_urls(await page.content(), page.url)
        if links:
            return links
        await asyncio.sleep(.25)
    return []


class MaterialDownloadManager:
    def __init__(
        self,
        db: Database,
        secret_dir: Path,
        download_dir: Path,
        *,
        elearn_http_factory: Callable[[dict[str, Any]], Any] | None = None,
        eeclass_http_factory: Callable[[dict[str, Any]], Any] | None = None,
        chromium_sandbox: bool = True,
    ):
        self.db = db
        self.secret_dir = Path(secret_dir)
        self.download_dir = Path(download_dir)
        self.chromium_sandbox = chromium_sandbox
        self._elearn_http_factory = elearn_http_factory or (lambda state: ElearnHttp(state, timeout=45.0))
        self._eeclass_http_factory = eeclass_http_factory or (lambda state: EeclassHttp(state, timeout=45.0))
        self._jobs: dict[str, DownloadJob] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def cleanup_expired(self) -> None:
        now = time.monotonic()
        expired = [
            job_id for job_id, job in self._jobs.items()
            if job.finished_at is not None and now - job.finished_at > JOB_TTL_SECONDS
        ]
        for job_id in expired:
            job = self._jobs.pop(job_id, None)
            self._tasks.pop(job_id, None)
            if job and job.file_path:
                job.file_path.unlink(missing_ok=True)

    def get_job(self, owner_id: str, job_id: str) -> DownloadJob | None:
        self.cleanup_expired()
        job = self._jobs.get(job_id)
        if not job or job.owner_id != owner_id:
            return None
        return job

    def purge_owner(self, owner_id: str) -> None:
        job_ids = [job_id for job_id, job in self._jobs.items() if job.owner_id == owner_id]
        for job_id in job_ids:
            task = self._tasks.pop(job_id, None)
            if task and not task.done():
                task.cancel()
            job = self._jobs.pop(job_id, None)
            if job and job.file_path:
                job.file_path.unlink(missing_ok=True)

    def load_selected_materials(self, owner_id: str, course_id: str, material_ids: list[str]) -> tuple[str, list[SelectedMaterial]]:
        unique_ids = list(dict.fromkeys(str(mid) for mid in material_ids if str(mid).strip()))
        if not unique_ids:
            raise ValueError("請至少選取一份教材。")
        if len(unique_ids) > MAX_SELECTED_MATERIALS:
            raise ValueError(f"單次最多只能下載 {MAX_SELECTED_MATERIALS} 份教材。")
        with self.db.session() as session:
            group = session.scalar(
                select(m.CourseGroup).where(m.CourseGroup.id == course_id, m.CourseGroup.owner_id == owner_id)
            )
            if not group:
                raise LookupError("找不到課程。")
            rows = session.execute(
                select(m.CourseMaterial, m.PlatformConnection)
                .join(m.CourseSource, m.CourseSource.id == m.CourseMaterial.source_course_id)
                .join(m.CourseSelection, m.CourseSelection.source_id == m.CourseSource.id)
                .join(m.PlatformConnection, m.PlatformConnection.id == m.CourseSource.connection_id)
                .where(
                    m.CourseMaterial.owner_id == owner_id,
                    m.CourseMaterial.id.in_(unique_ids),
                    m.CourseSelection.group_id == course_id,
                    m.CourseSelection.selection_state == "selected",
                )
            ).all()
            by_id = {
                material.id: SelectedMaterial(
                    id=material.id,
                    title=material.title,
                    section_title=material.section_title,
                    kind=material.kind,
                    source_url=material.source_url or "",
                    platform=connection.platform,
                    connection_id=connection.id,
                )
                for material, connection in rows
            }
            ordered = [by_id[mid] for mid in unique_ids if mid in by_id]
            if not ordered:
                raise LookupError("找不到已選取的教材。")
            return group.display_name or "course", ordered

    def start_job(self, owner_id: str, course_id: str, material_ids: list[str]) -> DownloadJob:
        self.cleanup_expired()
        course_name, materials = self.load_selected_materials(owner_id, course_id, material_ids)
        job = DownloadJob(
            id=str(uuid.uuid4()),
            owner_id=owner_id,
            course_id=course_id,
            course_name=course_name,
            total=len(materials),
            status="running",
        )
        self._jobs[job.id] = job
        task = asyncio.create_task(self._run_job(job, materials))
        self._tasks[job.id] = task
        return job

    def _load_session_state(self, connection_id: str, platform: str, owner_id: str) -> dict[str, Any] | None:
        with self.db.session() as session:
            state = session.get(m.SessionState, connection_id)
            envelope = state.encrypted_state if state else None
        if not envelope:
            return None
        return Vault(self.secret_dir).unseal(envelope, platform=platform, account_id=owner_id, purpose="session")

    async def _download_elearn_material(self, http: Any, material: SelectedMaterial) -> list[DownloadedFile]:
        parsed = urlparse(material.source_url)
        if parsed.scheme != "https" or parsed.hostname != ELEARN_HOST:
            raise ValueError("非 eLearn 檔案連結")
        if "/mod/url/" in parsed.path:
            raise ValueError("非檔案型教材（網頁或外部連結）")

        target_url = _with_query_param(material.source_url, "redirect", "1") if "/mod/resource/" in parsed.path else material.source_url
        content, content_type, disposition, final_url = await http.get_resource(target_url, max_bytes=MAX_SINGLE_FILE_BYTES)
        if _is_binary_response(content_type, disposition):
            return [DownloadedFile(resolve_filename(material.title, disposition, final_url, content_type), content, content_type)]

        html = content.decode("utf-8", errors="replace")
        if "/mod/page/" in parsed.path:
            # Only include attachments in the page body, not navigation or profile links.
            page = BeautifulSoup(html, "html.parser")
            body = page.select_one(".generalbox .no-overflow, #region-main .generalbox, [role=main], main")
            html = str(body) if body else html
        file_urls = extract_elearn_file_urls(html, final_url)
        if not file_urls:
            raise ValueError("找不到可直接下載的檔案")

        files: list[DownloadedFile] = []
        for file_url in file_urls[:20]:
            f_content, f_type, f_disp, f_final = await http.get_resource(file_url, max_bytes=MAX_SINGLE_FILE_BYTES)
            if _is_binary_response(f_type, f_disp):
                files.append(DownloadedFile(resolve_filename(material.title, f_disp, f_final, f_type), f_content, f_type))
        if not files:
            raise ValueError("找不到可直接下載的檔案")
        return files

    async def _download_eeclass_material(self, http: Any, material: SelectedMaterial, render=None) -> list[DownloadedFile]:
        parsed = urlparse(material.source_url)
        if parsed.scheme != "https" or parsed.hostname != EECLASS_HOST:
            raise ValueError("非 eeclass 檔案連結")

        content, content_type, disposition, final_url = await http.get_resource(material.source_url, max_bytes=MAX_SINGLE_FILE_BYTES)
        if _is_binary_response(content_type, disposition):
            return [DownloadedFile(resolve_filename(material.title, disposition, final_url, content_type), content, content_type)]

        html = content.decode("utf-8", errors="replace")
        file_urls = extract_eeclass_file_urls(html, final_url)
        if not file_urls and render and parsed.path.startswith("/media/doc/"):
            file_urls = await render(material)
        if not file_urls:
            raise ValueError("eeclass 頁面沒有可辨識的檔案連結，請開啟原教材查看下載選項")

        files: list[DownloadedFile] = []
        for file_url in file_urls[:20]:
            f_content, f_type, f_disp, f_final = await http.get_resource(file_url, max_bytes=MAX_SINGLE_FILE_BYTES)
            if _is_binary_response(f_type, f_disp):
                files.append(DownloadedFile(resolve_filename(material.title, f_disp, f_final, f_type), f_content, f_type))
        if not files:
            raise ValueError("此教材未提供可直接下載的檔案")
        return files

    async def _run_job(self, job: DownloadJob, materials: list[SelectedMaterial]) -> None:
        from .worker import LazyBrowser

        clients: dict[tuple[str, str], Any] = {}
        browser = LazyBrowser(chromium_sandbox=self.chromium_sandbox)
        render_slots = asyncio.Semaphore(2)

        async def render(material):
            async with render_slots:
                state = self._load_session_state(material.connection_id, "eeclass", job.owner_id)
                if not state:
                    raise EeclassSessionExpired
                try:
                    context = await browser.new_context(storage_state=state, service_workers="block", accept_downloads=False)
                    try:
                        return await rendered_eeclass_links(context, material.source_url)
                    finally:
                        await context.close()
                except BrowserError as exc:
                    raise EeclassNeedsBrowser from exc

        try:
            # Initialize one HTTP client per (platform, connection_id)
            for material in materials:
                key = (material.platform, material.connection_id)
                if key in clients:
                    continue
                storage_state = self._load_session_state(material.connection_id, material.platform, job.owner_id)
                if not storage_state:
                    clients[key] = None
                    continue
                if material.platform == "elearn":
                    client = self._elearn_http_factory(storage_state)
                elif material.platform == "eeclass":
                    client = self._eeclass_http_factory(storage_state)
                else:
                    client = None
                clients[key] = client if (client is not None and getattr(client, "usable", True)) else None

            semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
            downloaded: list[DownloadedFile] = []
            total_bytes = 0
            session_expired = False

            async def fetch_one(material: SelectedMaterial) -> tuple[SelectedMaterial, list[DownloadedFile] | None, str | None, bool]:
                client = clients.get((material.platform, material.connection_id))
                if client is None:
                    return material, None, "平台尚未登入或登入狀態遺失", True
                async with semaphore:
                    try:
                        if material.platform == "elearn":
                            files = await self._download_elearn_material(client, material)
                        elif material.platform == "eeclass":
                            files = await self._download_eeclass_material(client, material, render)
                        else:
                            return material, None, "不支援的平台", False
                        return material, files, None, False
                    except (ElearnSessionExpired, EeclassSessionExpired):
                        return material, None, "平台登入已過期，請先重新連接或更新課程", True
                    except (ElearnFileTooLarge, EeclassFileTooLarge):
                        return material, None, "單一檔案超過大小上限（100 MB）", False
                    except (ElearnUpstreamTimeout, EeclassUpstreamTimeout):
                        return material, None, "學校伺服器回應逾時", False
                    except EeclassRateLimited:
                        return material, None, "學校伺服器暫時限流，請稍後再試", False
                    except (ElearnNeedsBrowser, EeclassNeedsBrowser):
                        return material, None, "此教材需要透過瀏覽器開啟下載", False
                    except ValueError as exc:
                        return material, None, str(exc), False
                    except Exception:
                        return material, None, "下載時發生未預期的錯誤", False

            tasks = [asyncio.create_task(fetch_one(material)) for material in materials]
            for coro in asyncio.as_completed(tasks):
                material, files, reason, expired = await coro
                job.completed += 1
                if expired:
                    session_expired = True
                if files:
                    added_any = False
                    for item in files:
                        if total_bytes + len(item.content) > MAX_TOTAL_BYTES:
                            job.skipped.append(SkippedMaterial(material.id, material.title, "超過單次下載總容量上限（500 MB）"))
                            break
                        total_bytes += len(item.content)
                        downloaded.append(item)
                        added_any = True
                    if added_any:
                        job.downloaded_count += 1
                else:
                    job.skipped.append(SkippedMaterial(material.id, material.title, reason or "無法下載"))

            if not downloaded:
                job.status = "failed"
                if session_expired:
                    job.error_code = "session_expired"
                    job.error_message = "平台登入已過期，請先到連接設定重試或更新課程。"
                else:
                    reasons = "；".join(dict.fromkeys(item.reason for item in job.skipped[:3]))
                    job.error_code = "no_downloadable_files"
                    job.error_message = f"所選教材皆無法直接下載（{reasons}）。"
                return

            self.download_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            if len(downloaded) == 1 and not job.skipped:
                only = downloaded[0]
                out_path = self.download_dir / f"{job.id}.bin"
                out_path.write_bytes(only.content)
                job.file_path = out_path
                job.filename = only.filename
                job.media_type = (only.content_type.split(";", 1)[0].strip() or "application/octet-stream")
            else:
                used_names: set[str] = set()
                zip_path = self.download_dir / f"{job.id}.zip"
                with zipfile.ZipFile(zip_path, "w") as archive:
                    for item in downloaded:
                        arcname = deduplicate_filename(item.filename, used_names)
                        ext = Path(arcname).suffix.lower()
                        compression = zipfile.ZIP_STORED if ext in _STORED_ZIP_EXTENSIONS else zipfile.ZIP_DEFLATED
                        archive.writestr(arcname, item.content, compress_type=compression)
                    if job.skipped:
                        lines = ["以下選取的教材未能包含在此壓縮檔中：", ""]
                        for skip in job.skipped:
                            lines.append(f"- {skip.title}：{skip.reason}")
                        note_name = deduplicate_filename("下載說明.txt", used_names)
                        archive.writestr(note_name, "\n".join(lines).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
                safe_course = sanitize_filename(job.course_name, fallback="course")
                job.file_path = zip_path
                job.filename = f"{safe_course}_教材.zip"
                job.media_type = "application/zip"

            job.status = "succeeded"
        except Exception:
            job.status = "failed"
            job.error_code = "download_failed"
            job.error_message = "打包教材時發生錯誤，請稍後再試。"
        finally:
            job.finished_at = time.monotonic()
            await browser.close()
            for client in clients.values():
                if client is not None and hasattr(client, "aclose"):
                    try:
                        await client.aclose()
                    except Exception:
                        pass
