"""Local web GUI for the BurmeseOCR pipeline.

Run with:  python app.py  (then open http://127.0.0.1:8000)
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
import webbrowser
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pymupdf
import uvicorn
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import ai_client
import exporters
import ocr_engine
import surya_engine
import tts_engine

APP_NAME = "Burmese OCR Studio"
APP_VERSION = "1.2.0"
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, min(maximum, int(raw)))
    except ValueError:
        return default


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, min(maximum, float(raw)))
    except ValueError:
        return default


DATA_DIR = Path(os.environ.get("BURMESE_OCR_DATA_DIR") or (BASE_DIR / "data")).expanduser().resolve()
UPLOADS_DIR = DATA_DIR / "uploads"
JOBS_DIR = DATA_DIR / "jobs"
RESULTS_DIR = DATA_DIR / "results"
INCOMING_DIR = DATA_DIR / "incoming"
MAX_UPLOAD_MB = _env_int("BURMESE_OCR_MAX_UPLOAD_MB", 100, 1, 1024)
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
PAGE_TIMEOUT_SECONDS = _env_float("BURMESE_OCR_PAGE_TIMEOUT", 300.0, 10.0, 3600.0)

ACTIVE_STATUSES = {"queued", "processing"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}

logger = logging.getLogger("burmese_ocr")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _clean_error(exc: BaseException | str) -> str:
    text = str(exc).strip() if not isinstance(exc, str) else exc.strip()
    if not text:
        text = exc.__class__.__name__ if isinstance(exc, BaseException) else "Unknown error"
    text = re.sub(r"\s+", " ", text)
    if len(text) > 600:
        text = text[:597].rstrip() + "..."
    return text


def _fence_for(text: str) -> str:
    longest = max((len(match) for match in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def build_markdown(job: dict[str, Any], generated_at: datetime | None = None) -> str:
    """Build Markdown in the same shape as the upstream BurmeseOCR output."""
    generated = generated_at or datetime.now()
    lines: list[str] = [
        f"# OCR Results - {job.get('filename', 'document.pdf')}",
        "",
        f"Generated on: {generated.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        f"Total pages: {job.get('page_count', len(job.get('pages', [])))}",
        "",
        "---",
        "",
    ]
    for page in job.get("pages", []):
        page_status = page.get("status")
        if page_status == "done":
            text = page.get("text") or ""
        elif page_status == "error":
            text = f"Error: {page.get('error') or 'OCR failed on this page.'}"
        elif page_status == "skipped":
            text = "This page was not processed because the job was cancelled."
        else:
            text = "This page has not been processed yet."
        text = str(text).replace("\r\n", "\n").replace("\r", "\n").strip()
        fence = _fence_for(text)
        lines.extend(
            [
                f"## Page {page.get('page')}",
                "",
                f"{fence}burmese",
                text,
                fence,
                "",
                "---",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def build_plain_text(job: dict[str, Any]) -> str:
    parts: list[str] = []
    for page in job.get("pages", []):
        page_status = page.get("status")
        if page_status == "done":
            text = (page.get("text") or "").strip()
            if text:
                parts.append(text)
        elif page_status == "error":
            parts.append(
                f"[Page {page.get('page')}: {page.get('error') or 'OCR failed on this page.'}]"
            )
    return "\n\n".join(parts).strip() + ("\n" if parts else "")


class JobError(Exception):
    """Base class for job-manager errors."""


class JobNotFound(JobError):
    pass


class JobConflict(JobError):
    pass


class JobManager:
    """Persistent job queue with a single background OCR worker."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = Path(data_dir)
        self._uploads_dir = self._data_dir / "uploads"
        self._jobs_dir = self._data_dir / "jobs"
        self._results_dir = self._data_dir / "results"
        self._incoming_dir = self._data_dir / "incoming"
        for directory in (
            self._uploads_dir,
            self._jobs_dir,
            self._results_dir,
            self._incoming_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

        # Remove incomplete uploads left behind by a crash or shutdown.
        for leftover in self._incoming_dir.glob("*"):
            if leftover.is_file():
                try:
                    leftover.unlink()
                except OSError:
                    pass

        self._lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._cancels: dict[str, threading.Event] = {}
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._load_jobs()

    # ------------------------------------------------------------------ store
    def _job_path(self, job_id: str) -> Path:
        return self._jobs_dir / f"{job_id}.json"

    def _save(self, job: dict[str, Any]) -> None:
        pages = job.get("pages") or []
        job["pages_done"] = sum(1 for page in pages if page.get("status") == "done")
        job["pages_failed"] = sum(1 for page in pages if page.get("status") == "error")
        job["chars"] = sum(
            len(page.get("text") or "") for page in pages if page.get("status") == "done"
        )
        path = self._job_path(job["id"])
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)

    def _load_jobs(self) -> None:
        for path in sorted(self._jobs_dir.glob("*.json")):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                logger.warning("Skipping unreadable job record: %s", path.name)
                continue
            if (
                not isinstance(job, dict)
                or not isinstance(job.get("id"), str)
                or job["id"] != path.stem
                or not isinstance(job.get("pages"), list)
            ):
                logger.warning("Skipping invalid job record: %s", path.name)
                continue

            for index, page in enumerate(job["pages"]):
                if not isinstance(page, dict):
                    page = {}
                    job["pages"][index] = page
                page.setdefault("page", index + 1)
                page.setdefault("status", "pending")
                page.setdefault("text", "")
                page.setdefault("error", None)
                page.setdefault("duration_ms", None)

            if job.get("status") in ACTIVE_STATUSES:
                message = (
                    "The local server stopped before this job finished. "
                    "Upload the PDF again to retry."
                )
                for page in job["pages"]:
                    if page.get("status") in ("pending", "processing"):
                        page["status"] = "error"
                        page["text"] = page.get("text") or ""
                        page["error"] = message
                job["status"] = "failed"
                job["error"] = message
                job["finished_at"] = job.get("finished_at") or _now_iso()
                job["cancel_requested"] = False
                self._save(job)

            self._jobs[job["id"]] = job

    def _summary(self, job: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "id",
            "filename",
            "size_bytes",
            "page_count",
            "status",
            "progress",
            "current_page",
            "pages_done",
            "pages_failed",
            "options",
            "created_at",
            "started_at",
            "finished_at",
            "cancel_requested",
            "warning",
            "error",
            "duration_ms",
            "chars",
        )
        summary = {key: copy.deepcopy(job.get(key)) for key in keys}
        summary["pages_done"] = int(summary.get("pages_done") or 0)
        summary["pages_failed"] = int(summary.get("pages_failed") or 0)
        summary["progress"] = float(summary.get("progress") or 0.0)
        return summary

    # ------------------------------------------------------------- public API
    def start(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._stop.clear()
            self._worker = threading.Thread(
                target=self._worker_loop, name="burmese-ocr-worker", daemon=True
            )
            self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put("")
        worker = self._worker
        if worker is not None:
            worker.join(timeout=5.0)

    def create_job(
        self,
        *,
        filename: str,
        page_count: int,
        size_bytes: int,
        options: dict[str, Any],
        upload_path: Path,
    ) -> dict[str, Any]:
        with self._lock:
            job_id = uuid.uuid4().hex[:12]
            while job_id in self._jobs:
                job_id = uuid.uuid4().hex[:12]
            stored_pdf = self._uploads_dir / f"{job_id}.pdf"
            os.replace(upload_path, stored_pdf)

            now = _now_iso()
            job: dict[str, Any] = {
                "id": job_id,
                "filename": filename,
                "size_bytes": int(size_bytes),
                "page_count": int(page_count),
                "status": "queued",
                "progress": 0.0,
                "current_page": 0,
                "pages_done": 0,
                "pages_failed": 0,
                "chars": 0,
                "options": copy.deepcopy(options),
                "pages": [
                    {
                        "page": index + 1,
                        "status": "pending",
                        "text": "",
                        "error": None,
                        "duration_ms": None,
                    }
                    for index in range(page_count)
                ],
                "error": None,
                "warning": None,
                "result_file": None,
                "cancel_requested": False,
                "created_at": now,
                "started_at": None,
                "finished_at": None,
                "duration_ms": None,
            }
            self._jobs[job_id] = job
            self._cancels[job_id] = threading.Event()
            try:
                self._save(job)
            except Exception:
                self._jobs.pop(job_id, None)
                self._cancels.pop(job_id, None)
                try:
                    stored_pdf.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            self._queue.put(job_id)
            return copy.deepcopy(job)

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            summaries = [self._summary(job) for job in self._jobs.values()]
        summaries.sort(key=lambda job: (job.get("created_at") or "", job.get("id") or ""), reverse=True)
        return summaries[:limit]

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobNotFound("This OCR job no longer exists.")
            return copy.deepcopy(job)

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobNotFound("This OCR job no longer exists.")
            job_status = job.get("status")
            if job_status not in ACTIVE_STATUSES:
                raise JobConflict(f"This job is already {job_status}.")
            if job_status == "queued":
                cancel = self._cancels.get(job_id)
                if cancel is not None:
                    cancel.set()
                self._mark_cancelled(job)
                self._save(job)
                return copy.deepcopy(job)
            if not job.get("cancel_requested"):
                job["cancel_requested"] = True
                cancel = self._cancels.get(job_id)
                if cancel is not None:
                    cancel.set()
                self._save(job)
            return copy.deepcopy(job)

    def delete_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise JobNotFound("This OCR job no longer exists.")
            if job.get("status") in ACTIVE_STATUSES:
                raise JobConflict("Cancel this job before removing it.")
            try:
                self._job_path(job_id).unlink(missing_ok=True)
            except OSError as exc:
                raise JobError(f"Could not remove the job record: {exc}") from exc
            self._jobs.pop(job_id, None)
            cancel = self._cancels.pop(job_id, None)
            if cancel is not None:
                cancel.set()
            for path in (
                self._uploads_dir / f"{job_id}.pdf",
                self._results_dir / f"{job_id}.md",
                self._results_dir / f"{job_id}.txt",
            ):
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not remove %s: %s", path, exc)

    def read_markdown(self, job: dict[str, Any]) -> str:
        path = self._results_dir / f"{job['id']}.md"
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return build_markdown(job)

    def page_image_png(self, job: dict[str, Any], page_index: int, dpi: int = 110) -> bytes:
        """Render one original PDF page to PNG for the side-by-side review view."""
        pdf_path = self._uploads_dir / f"{job['id']}.pdf"
        if not pdf_path.is_file():
            raise JobNotFound("The original PDF for this job is no longer available.")
        try:
            document = pymupdf.open(pdf_path)
        except Exception as exc:
            raise JobError(f"Could not open the original PDF: {_clean_error(exc)}") from exc
        try:
            if page_index < 0 or page_index >= len(document):
                raise JobNotFound("That page does not exist in this PDF.")
            pixmap = document[page_index].get_pixmap(dpi=dpi, alpha=False)
            return pixmap.tobytes("png")
        finally:
            document.close()

    # ---------------------------------------------------------------- worker
    @staticmethod
    def _mark_cancelled(job: dict[str, Any]) -> None:
        for page in job.get("pages", []):
            if page.get("status") in ("pending", "processing"):
                page["status"] = "skipped"
                page["error"] = None
        job["status"] = "cancelled"
        job["cancel_requested"] = False
        job["finished_at"] = _now_iso()

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if not job_id or self._stop.is_set():
                continue
            try:
                self._process_job(job_id)
            except Exception:  # Keep the queue alive no matter what.
                logger.exception("Unexpected error while processing job %s", job_id)

    def _process_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.get("status") != "queued":
                self._cancels.pop(job_id, None)
                return
            cancel = self._cancels.setdefault(job_id, threading.Event())
            if job.get("cancel_requested"):
                cancel.set()
            if cancel.is_set():
                self._mark_cancelled(job)
                self._save(job)
                self._cancels.pop(job_id, None)
                return
            job["status"] = "processing"
            job["started_at"] = _now_iso()
            job["current_page"] = 0
            job["error"] = None
            job["warning"] = None
            self._save(job)
            pdf_path = self._uploads_dir / f"{job_id}.pdf"
            options = dict(job["options"])
            page_count = int(job["page_count"])

        started_monotonic = time.monotonic()
        doc: pymupdf.Document | None = None

        try:
            engine_id = str(options.get("engine") or "tesseract").lower()
            if engine_id == "surya":
                engine_status = surya_engine.inspect_engine()
                if not engine_status.get("ready"):
                    raise RuntimeError(
                        "Surya OCR engine is not ready: "
                        + " ".join(engine_status.get("issues") or [])
                    )
            elif engine_id == "tesseract":
                engine_status = ocr_engine.inspect_engine()
                if not engine_status.get("ready"):
                    raise RuntimeError(
                        "OCR engine is not ready: "
                        + " ".join(engine_status.get("issues") or [])
                    )
                ocr_engine.configure_engine(engine_status)
            else:
                raise RuntimeError(f"Unknown OCR engine: {engine_id}")

            if not pdf_path.is_file():
                raise RuntimeError("The uploaded PDF is no longer available on disk.")
            doc = pymupdf.open(pdf_path)
            if len(doc) != page_count:
                raise RuntimeError(
                    "The PDF changed on disk and can no longer be processed. Please upload it again."
                )

            for index in range(page_count):
                if cancel.is_set():
                    break

                with self._lock:
                    job = self._jobs[job_id]
                    job["current_page"] = index + 1
                    page = job["pages"][index]
                    page["status"] = "processing"
                    page["error"] = None
                    self._save(job)

                started = time.perf_counter()
                try:
                    if engine_id == "surya":
                        text = surya_engine.ocr_page(
                            doc[index],
                            zoom=float(options["zoom"]),
                            timeout=PAGE_TIMEOUT_SECONDS,
                        )
                    else:
                        text = ocr_engine.ocr_page(
                            doc[index],
                            languages=options["languages"],
                            psm=int(options["psm"]),
                            zoom=float(options["zoom"]),
                            cleanup=bool(options.get("cleanup", True)),
                            timeout=PAGE_TIMEOUT_SECONDS,
                        )
                except Exception as exc:
                    duration_ms = int((time.perf_counter() - started) * 1000)
                    error_text = _clean_error(exc)
                    logger.warning(
                        "OCR error on job %s page %s: %s", job_id, index + 1, error_text
                    )
                    with self._lock:
                        job = self._jobs[job_id]
                        page = job["pages"][index]
                        page.update(
                            {
                                "status": "error",
                                "text": "",
                                "error": error_text,
                                "duration_ms": duration_ms,
                            }
                        )
                        total = len(job["pages"])
                        job["progress"] = round(((index + 1) / total) * 100.0, 1) if total else 0.0
                        self._save(job)
                else:
                    duration_ms = int((time.perf_counter() - started) * 1000)
                    with self._lock:
                        job = self._jobs[job_id]
                        page = job["pages"][index]
                        page.update(
                            {
                                "status": "done",
                                "text": text,
                                "error": None,
                                "duration_ms": duration_ms,
                            }
                        )
                        total = len(job["pages"])
                        job["progress"] = round(((index + 1) / total) * 100.0, 1) if total else 0.0
                        job["current_page"] = index + 1
                        self._save(job)

            if cancel.is_set():
                with self._lock:
                    job = self._jobs.get(job_id)
                    if job is not None:
                        job["duration_ms"] = int((time.monotonic() - started_monotonic) * 1000)
                        self._mark_cancelled(job)
                        self._save(job)
                return

            with self._lock:
                job = self._jobs[job_id]
                pages = job["pages"]
                failed = [page for page in pages if page.get("status") == "error"]
                done = [page for page in pages if page.get("status") == "done"]
                job["progress"] = 100.0
                job["current_page"] = len(pages)
                job["duration_ms"] = int((time.monotonic() - started_monotonic) * 1000)
                if failed and not done:
                    job["status"] = "failed"
                    job["error"] = (
                        f"OCR could not read any of the {len(pages)} page(s): "
                        f"{failed[0].get('error') or 'unknown error'}"
                    )
                else:
                    job["status"] = "completed"
                    job["error"] = None
                    if failed:
                        job["warning"] = (
                            f"{len(failed)} of {len(pages)} page(s) could not be read. "
                            "See the page details below."
                        )
                job["finished_at"] = _now_iso()
                job["cancel_requested"] = False
                result_path = self._results_dir / f"{job_id}.md"
                result_path.write_text(build_markdown(job), encoding="utf-8")
                job["result_file"] = result_path.name
                self._save(job)

        except Exception as exc:
            error_text = _clean_error(exc)
            logger.exception("OCR job %s failed: %s", job_id, error_text)
            with self._lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    for page in job["pages"]:
                        if page.get("status") in ("pending", "processing"):
                            page["status"] = "error"
                            page["text"] = page.get("text") or ""
                            page["error"] = error_text
                    job["status"] = "failed"
                    job["error"] = error_text
                    job["finished_at"] = _now_iso()
                    job["cancel_requested"] = False
                    job["duration_ms"] = int((time.monotonic() - started_monotonic) * 1000)
                    self._save(job)
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    pass
            with self._lock:
                self._cancels.pop(job_id, None)


manager = JobManager(DATA_DIR)
ai_settings = ai_client.AISettingsStore(DATA_DIR)


class RefineRequest(BaseModel):
    text: str = Field(default="", max_length=ai_client.MAX_TEXT_CHARS + 10)
    instruction: str | None = Field(
        default=None, max_length=ai_client.MAX_INSTRUCTION_CHARS + 10
    )


class ExportPage(BaseModel):
    page: int = Field(ge=1, le=100_000)
    text: str = Field(default="", max_length=2_000_000)


class ExportRequest(BaseModel):
    filename: str = Field(default="document.pdf", max_length=300)
    pages: list[ExportPage] = Field(default_factory=list, max_length=2_000)


class TTSRequest(BaseModel):
    text: str = Field(default="", max_length=tts_engine.MAX_TEXT_CHARS + 10)
    voice: str = Field(default="", max_length=60)


@asynccontextmanager
async def lifespan(_: FastAPI):
    manager.start()
    try:
        yield
    finally:
        manager.stop()
        surya_engine.shutdown()
        tts_engine.shutdown()


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="Local web interface for the yethihahtwe/BurmeseOCR pipeline.",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
)


@app.middleware("http")
async def add_api_cache_headers(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        if not (request.url.path.endswith("/image") and response.status_code == 200):
            response.headers["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------ helpers
def _sanitize_display_filename(raw: str | None) -> str:
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ord(ch) >= 32 and ord(ch) != 127).strip().strip(".")
    if not name:
        name = "document.pdf"
    if len(name) > 180:
        stem, suffix = os.path.splitext(name)
        name = stem[: max(1, 180 - len(suffix))] + suffix
    return name


def _download_stem(filename: str) -> str:
    stem = Path(filename).stem or "document"
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")
    return stem[:80] or "document"


async def _write_upload(upload: UploadFile, destination: Path) -> int:
    total = 0
    head = bytearray()
    try:
        with destination.open("wb") as output:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=(
                            f"This PDF is larger than the {MAX_UPLOAD_MB} MB limit. "
                            "Increase BURMESE_OCR_MAX_UPLOAD_MB to allow bigger files."
                        ),
                    )
                if len(head) < 1024:
                    head.extend(chunk[: 1024 - len(head)])
                output.write(chunk)
    except HTTPException:
        raise
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not save the uploaded file: {exc}",
        ) from exc
    finally:
        await upload.close()

    if total == 0:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")
    if b"%PDF-" not in bytes(head):
        raise HTTPException(status_code=400, detail="That file doesn't look like a PDF.")
    return total


# -------------------------------------------------------------------- routes
def _engine_catalog() -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    tesseract = ocr_engine.inspect_engine()
    surya = surya_engine.inspect_engine()
    engines = [
        {
            "id": "tesseract",
            "name": "Tesseract 5",
            "short_label": "Tesseract",
            "ready": bool(tesseract.get("ready")),
            "issues": list(tesseract.get("issues") or []),
            "warnings": list(tesseract.get("warnings") or []),
            "description": "Fast whole-page OCR using Tesseract. Language, layout and cleanup options apply.",
        },
        {
            "id": "surya",
            "name": "Surya Burmese (GGUF)",
            "short_label": "Surya Burmese",
            "ready": bool(surya.get("ready")),
            "issues": list(surya.get("issues") or []),
            "warnings": list(surya.get("warnings") or []),
            "description": "Layout- and table-aware full-page OCR for Burmese/Pali using the local Surya GGUF model via llama.cpp.",
        },
    ]
    return tesseract, surya, engines


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    engine, surya, engines = _engine_catalog()
    engine["surya"] = surya
    engine["engines"] = engines
    engine["tts"] = tts_engine.inspect_engine()
    engine["ready"] = any(item["ready"] for item in engines)
    engine["limits"] = {
        "max_upload_mb": MAX_UPLOAD_MB,
        "page_timeout_seconds": PAGE_TIMEOUT_SECONDS,
    }
    engine["app"] = {"name": APP_NAME, "version": APP_VERSION}
    return engine


@app.get("/api/jobs")
def api_list_jobs(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    jobs = manager.list_jobs(limit=limit)
    return {"jobs": jobs, "active": sum(1 for job in jobs if job.get("status") in ACTIVE_STATUSES)}


@app.post("/api/jobs", status_code=status.HTTP_202_ACCEPTED)
async def api_create_job(
    file: UploadFile = File(...),
    engine: str = Form("tesseract"),
    languages: str = Form(ocr_engine.DEFAULT_LANGUAGES),
    psm: int = Form(ocr_engine.DEFAULT_PSM),
    zoom: float = Form(float(ocr_engine.DEFAULT_ZOOM)),
    cleanup: bool = Form(True),
) -> dict[str, Any]:
    engine_id = (engine or "tesseract").strip().lower()
    tesseract_status, surya_status, engines = _engine_catalog()
    engine_map = {item["id"]: item for item in engines}
    if engine_id not in engine_map:
        raise HTTPException(
            status_code=400,
            detail="Unknown OCR engine. Choose tesseract or surya.",
        )
    selected = engine_map[engine_id]
    if not selected["ready"]:
        detail = f"{selected['name']} is not ready. " + " ".join(selected.get("issues") or [])
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)

    filename = _sanitize_display_filename(file.filename)
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF files are supported. Choose a .pdf file and try again.",
        )

    if engine_id == "tesseract":
        languages = (languages or "").strip().lower()
        if not ocr_engine.LANGUAGES_RE.fullmatch(languages):
            raise HTTPException(
                status_code=400, detail="Invalid language selection. Use values like mya+eng."
            )
        requested_languages = languages.split("+")
        available_languages = set((tesseract_status.get("tessdata") or {}).get("languages") or [])
        missing_languages = [lang for lang in requested_languages if lang not in available_languages]
        if missing_languages:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Tesseract language data is not installed for: "
                    + ", ".join(missing_languages)
                    + ". Install the language pack and recheck the engine."
                ),
            )

        if psm not in ocr_engine.ALLOWED_PSM:
            raise HTTPException(
                status_code=400,
                detail="Invalid page layout mode. Choose 3, 4, 6 or 11.",
            )
    else:
        # Surya handles Burmese/Pali and layout internally; ignore Tesseract-only knobs.
        languages = "mya+eng"
        psm = int(ocr_engine.DEFAULT_PSM)
        cleanup = False

    if zoom not in ocr_engine.ALLOWED_ZOOM:
        raise HTTPException(
            status_code=400,
            detail="Invalid render resolution. Choose 2, 3 or 4.",
        )

    temp_path = INCOMING_DIR / f"upload_{uuid.uuid4().hex}.pdf"
    try:
        size_bytes = await _write_upload(file, temp_path)

        try:
            document = pymupdf.open(temp_path)
        except Exception as exc:
            logger.info("Rejected unreadable PDF %s: %s", filename, exc)
            raise HTTPException(
                status_code=400,
                detail="Could not read this PDF. It may be damaged or password-protected.",
            ) from exc
        try:
            if document.needs_pass:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Password-protected PDFs are not supported. "
                        "Remove the password and upload it again."
                    ),
                )
            page_count = len(document)
        finally:
            document.close()

        if page_count < 1:
            raise HTTPException(status_code=400, detail="This PDF has no pages.")

        options = {
            "engine": engine_id,
            "languages": languages,
            "psm": int(psm),
            "zoom": float(zoom),
            "cleanup": bool(cleanup),
        }
        return manager.create_job(
            filename=filename,
            page_count=page_count,
            size_bytes=size_bytes,
            options=options,
            upload_path=temp_path,
        )
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    try:
        return manager.get_job(job_id)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/jobs/{job_id}/pages/{page_index}/image")
def api_page_image(
    job_id: str,
    page_index: int,
    dpi: int = Query(110, ge=72, le=150),
) -> Response:
    """Original PDF page as a PNG for side-by-side review."""
    try:
        job = manager.get_job(job_id)
        if page_index < 0 or page_index >= int(job.get("page_count") or 0):
            raise JobNotFound("That page does not exist in this PDF.")
        content = manager.page_image_png(job, page_index, dpi=dpi)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except JobError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str) -> dict[str, Any]:
    try:
        return manager.cancel_job(job_id)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except JobConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: str) -> dict[str, Any]:
    try:
        manager.delete_job(job_id)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except JobConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except JobError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"ok": True, "id": job_id}


@app.get("/api/jobs/{job_id}/download")
def api_download(job_id: str, format: str = "md") -> Response:
    try:
        job = manager.get_job(job_id)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if job.get("status") in ACTIVE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail="This job is still processing. Wait for it to finish before downloading.",
        )
    if int(job.get("pages_done") or 0) == 0:
        raise HTTPException(
            status_code=409, detail="There is no extracted text to download yet."
        )

    file_format = (format or "md").strip().lower()
    if file_format == "md":
        content = manager.read_markdown(job)
        extension = "md"
        media_type = "text/markdown; charset=utf-8"
    elif file_format == "txt":
        content = build_plain_text(job)
        extension = "txt"
        media_type = "text/plain; charset=utf-8"
    else:
        raise HTTPException(status_code=400, detail="format must be either md or txt.")

    download_name = f"{_download_stem(job['filename'])}_extracted.{extension}"
    headers = {
        "Content-Disposition": (
            f'attachment; filename="ocr_result_extracted.{extension}"; '
            f"filename*=UTF-8''{quote(download_name)}"
        )
    }
    return Response(content=content.encode("utf-8"), media_type=media_type, headers=headers)


# ------------------------------------------------------------------ AI layer
@app.get("/api/ai/settings")
def api_ai_settings() -> dict[str, Any]:
    return ai_settings.public()


@app.put("/api/ai/settings")
def api_ai_settings_update(payload: Any = Body(...)) -> dict[str, Any]:
    try:
        return ai_settings.update(payload)
    except ai_client.AIError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.post("/api/ai/test")
def api_ai_test(payload: Any = Body(default=None)) -> dict[str, Any]:
    try:
        return ai_settings.test_connection(payload)
    except ai_client.AIError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.post("/api/ai/refine")
def api_ai_refine(request: RefineRequest) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        refined = ai_settings.refine(request.text, request.instruction)
    except ai_client.AIError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {
        "text": refined,
        "model": ai_settings.load().get("model") or "",
        "characters_before": len(request.text),
        "characters_after": len(refined),
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


# ------------------------------------------------------------------ text-to-speech
@app.post("/api/tts")
def api_tts(request: TTSRequest) -> Response:
    try:
        audio = tts_engine.synthesize(request.text, request.voice or None)
    except tts_engine.TTSError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("TTS synthesis failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail=f"Could not synthesize speech: {_clean_error(exc)}",
        ) from exc
    return Response(
        content=audio,
        media_type="audio/wav",
        headers={
            "Content-Disposition": 'inline; filename="speech.wav"',
            "Cache-Control": "no-store",
        },
    )


# ------------------------------------------------------------------- exports
def _export_response(file_format: str, request: ExportRequest) -> Response:
    pages = [page.model_dump() for page in request.pages]
    try:
        if file_format == "pdf":
            content = exporters.build_pdf(request.filename, pages)
            media_type = "application/pdf"
        else:
            content = exporters.build_docx(request.filename, pages)
            media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    except exporters.ExportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Export failed (%s): %s", file_format, exc)
        raise HTTPException(
            status_code=500,
            detail=f"Could not build the {file_format.upper()} export: {_clean_error(exc)}",
        ) from exc

    download_name = f"{_download_stem(request.filename)}_edited.{file_format}"
    headers = {
        "Content-Disposition": (
            f'attachment; filename="ocr_edited.{file_format}"; '
            f"filename*=UTF-8''{quote(download_name)}"
        )
    }
    return Response(content=content, media_type=media_type, headers=headers)


@app.post("/api/export/pdf")
def api_export_pdf(request: ExportRequest) -> Response:
    return _export_response("pdf", request)


@app.post("/api/export/docx")
def api_export_docx(request: ExportRequest) -> Response:
    return _export_response("docx", request)


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} local server")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the app in the default browser once the server starts.",
    )
    args = parser.parse_args()

    if args.open:
        display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
        url = f"http://{display_host}:{args.port}/"
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
