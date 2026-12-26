"""Surya Burmese GGUF OCR engine for Burmese OCR Studio.

Runs pndaza/surya-ocr-burmese-8bit-GGUF locally with llama.cpp and the
``surya-ocr`` Python client. The GGUF files are served by a private
``llama-server`` process that is started on first use. The server is stopped
automatically after a configurable idle period (freeing GPU/CPU memory) and
restarted transparently on the next OCR request.
"""

from __future__ import annotations

import atexit
import html as html_lib
import importlib.util
import logging
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pymupdf
from PIL import Image

BASE_DIR = Path(__file__).resolve().parent
MODEL_ALIAS = "surya-ocr-burmese"
MODEL_REPO = "pndaza/surya-ocr-burmese-8bit-GGUF"
MODEL_FILE = "surya-ocr-burmese-Q8_0.gguf"
MMPROJ_FILE = "surya-ocr-burmese-mmproj-F16.gguf"
DEFAULT_ZOOM = 3
DEFAULT_CTX_SIZE = 12288
DEFAULT_NGL = 99
DEFAULT_STARTUP_TIMEOUT = 120.0
DEFAULT_IDLE_TIMEOUT = 300.0
IDLE_CHECK_INTERVAL = 15.0
LOGGER_NAME = "burmese_ocr.surya"

logger = logging.getLogger(LOGGER_NAME)

_SERVER_LOCK = threading.RLock()
_PREDICTOR_LOCK = threading.RLock()
_SERVER: "_LlamaServer | None" = None
_PREDICTOR: Any = None
_PREDICTOR_URL: str | None = None
_IDLE_STOP = threading.Event()
_IDLE_THREAD: threading.Thread | None = None


def _data_dir() -> Path:
    raw = os.environ.get("BURMESE_OCR_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return (BASE_DIR / "data").resolve()


def _model_paths() -> tuple[Path, Path]:
    model_dir = _data_dir() / "models" / "surya-ocr-burmese"
    model = Path(
        os.environ.get("BURMESE_OCR_SURYA_MODEL_PATH")
        or (model_dir / MODEL_FILE)
    ).expanduser()
    mmproj = Path(
        os.environ.get("BURMESE_OCR_SURYA_MMPROJ_PATH")
        or (model_dir / MMPROJ_FILE)
    ).expanduser()
    return model, mmproj


def _env_positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _env_timeout(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return max(0.0, default)
    try:
        value = float(raw)
    except ValueError:
        return max(0.0, default)
    return max(0.0, value)


def surya_idle_timeout() -> float:
    """Seconds of inactivity before llama-server is stopped (0 = never unload)."""
    return _env_timeout("BURMESE_OCR_SURYA_IDLE_TIMEOUT", DEFAULT_IDLE_TIMEOUT)


def _should_stop_idle(server: Any, now: float, timeout: float) -> bool:
    """Idle-stop decision, kept as a pure function for tests."""
    return (
        timeout > 0
        and bool(getattr(server, "running", False))
        and not bool(getattr(server, "busy", False))
        and now - float(getattr(server, "last_used", 0.0)) > timeout
    )


def find_llama_server() -> str | None:
    """Locate a llama.cpp llama-server binary, including LM Studio's bundled one."""
    for env_name in (
        "BURMESE_OCR_SURYA_LLAMA_SERVER",
        "LLAMA_CPP_BINARY",
        "LLAMA_SERVER_BIN",
    ):
        raw = os.environ.get(env_name, "").strip().strip('"')
        if not raw:
            continue
        candidate = Path(raw).expanduser()
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(raw)
        if found:
            return found

    found = shutil.which("llama-server")
    if found:
        return found

    home = Path.home()
    candidates: list[Path] = []
    if sys.platform == "win32":
        backend_root = home / ".lmstudio" / "extensions" / "backends"
        if backend_root.is_dir():
            for directory in backend_root.glob("llama.cpp-*"):
                exe = directory / "llama-server.exe"
                if exe.is_file():
                    candidates.append(exe)
        candidates.extend(
            [
                Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
                / "llama.cpp"
                / "llama-server.exe",
                home / "llama.cpp" / "build" / "bin" / "Release" / "llama-server.exe",
                home / "llama.cpp" / "build" / "bin" / "llama-server.exe",
            ]
        )
    else:
        candidates.extend(
            [
                Path("/opt/homebrew/bin/llama-server"),
                Path("/usr/local/bin/llama-server"),
                Path("/usr/bin/llama-server"),
                home / ".lmstudio" / "extensions" / "backends" / "llama-server",
            ]
        )

    existing = [candidate for candidate in candidates if candidate.is_file()]
    if not existing:
        return None

    def rank(path: Path) -> tuple[int, int, tuple[int, int, int], float]:
        name = str(path).lower()
        match = re.search(r"(\d+)\.(\d+)\.(\d+)", name)
        version = tuple(int(part) for part in match.groups()) if match else (0, 0, 0)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        return (
            1 if "cuda12" in name else 0,
            1 if "nvidia-cuda" in name else 0,
            version,
            mtime,
        )

    existing.sort(key=rank, reverse=True)
    return str(existing[0])


def _llama_version(binary: str | None) -> str | None:
    if not binary:
        return None
    try:
        completed = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if sys.platform == "win32"
            else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [line.strip() for line in (completed.stdout + "\n" + completed.stderr).splitlines() if line.strip()]
    return lines[0] if lines else None


def inspect_engine() -> dict[str, Any]:
    """Report whether the Surya package, GGUF model and llama-server are ready."""
    issues: list[str] = []
    warnings: list[str] = []

    package_available = importlib.util.find_spec("surya") is not None
    if not package_available:
        issues.append(
            "The surya-ocr Python package is not installed. Run: python -m pip install surya-ocr beautifulsoup4"
        )
    elif importlib.util.find_spec("bs4") is None:
        issues.append(
            "beautifulsoup4 is not installed (needed to parse Surya output). "
            "Run: python -m pip install beautifulsoup4"
        )
    else:
        try:
            from importlib.metadata import version

            package_version = version("surya-ocr")
        except Exception:
            package_version = "installed"

    model_path, mmproj_path = _model_paths()
    model_ok = model_path.is_file() and model_path.stat().st_size > 1_000_000
    mmproj_ok = mmproj_path.is_file() and mmproj_path.stat().st_size > 1_000_000
    if not model_ok:
        issues.append(
            f"Surya model file is missing: {model_path}. Download {MODEL_FILE} from {MODEL_REPO}."
        )
    if not mmproj_ok:
        issues.append(
            f"Surya vision projector is missing: {mmproj_path}. Download {MMPROJ_FILE} from {MODEL_REPO}."
        )

    binary = find_llama_server()
    if not binary:
        issues.append(
            "llama-server (llama.cpp) was not found. Install llama.cpp or set "
            "BURMESE_OCR_SURYA_LLAMA_SERVER to llama-server.exe."
        )

    ready = not issues
    server = _SERVER
    return {
        "id": "surya",
        "name": "Surya Burmese (GGUF)",
        "ready": ready,
        "package_version": package_version,
        "server_running": bool(server is not None and server.running),
        "idle_timeout_seconds": surya_idle_timeout(),
        "model": {
            "path": str(model_path),
            "name": model_path.name,
            "available": model_ok,
            "repo": MODEL_REPO,
            "license": "OpenRAIL-M (modified)",
        },
        "mmproj": {
            "path": str(mmproj_path),
            "name": mmproj_path.name,
            "available": mmproj_ok,
        },
        "llama_server": {
            "path": binary,
            "version": _llama_version(binary),
        },
        "issues": issues,
        "warnings": warnings,
        "download": {
            "repo": MODEL_REPO,
            "files": [MODEL_FILE, MMPROJ_FILE],
        },
        "defaults": {"zoom": DEFAULT_ZOOM},
    }


def _clean_error(exc: BaseException | str) -> str:
    text = re.sub(r"\s+", " ", str(exc)).strip() or exc.__class__.__name__
    return text[:600]


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tail_file(path: Path, max_chars: int = 500) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return " ".join(text.splitlines()[-4:])[-max_chars:]


def _health_ok(base_url: str, timeout: float = 1.5) -> bool:
    try:
        response = httpx.get(f"{base_url}/health", timeout=timeout)
        return response.status_code == 200
    except httpx.HTTPError:
        return False


class _LlamaServer:
    """Private llama-server process serving the Surya GGUF on a free loopback port."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._process: subprocess.Popen[bytes] | None = None
        self._log_fp: Any = None
        self._log_path: Path | None = None
        self._base_url: str | None = None
        self._last_used = 0.0
        self._busy = 0

    @property
    def running(self) -> bool:
        with self._lock:
            return bool(
                self._process is not None
                and self._process.poll() is None
                and self._base_url
            )

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy > 0

    @property
    def last_used(self) -> float:
        with self._lock:
            return self._last_used

    def begin_use(self) -> None:
        """Mark the server in use and reset the idle countdown."""
        with self._lock:
            self._busy += 1
            self._last_used = time.monotonic()

    def end_use(self) -> None:
        """Release the server; the idle countdown restarts from now."""
        with self._lock:
            self._busy = max(0, self._busy - 1)
            self._last_used = time.monotonic()

    def ensure_started(self, startup_timeout: float = DEFAULT_STARTUP_TIMEOUT) -> str:
        with self._lock:
            if self.running and self._base_url:
                if _health_ok(self._base_url):
                    self._last_used = time.monotonic()
                    return self._base_url
                self._stop_locked()

            info = inspect_engine()
            if not info.get("ready"):
                raise RuntimeError(
                    "Surya OCR is not ready: " + " ".join(info.get("issues") or [])
                )
            model_path, mmproj_path = _model_paths()
            binary = find_llama_server()
            if not binary:
                raise RuntimeError("llama-server is not available.")

            port = _find_free_port()
            base_url = f"http://127.0.0.1:{port}"
            log_dir = _data_dir() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "surya_llama_server.log"
            log_fp = log_path.open("wb")

            cmd = [
                binary,
                "-m",
                str(model_path),
                "--mmproj",
                str(mmproj_path),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--ctx-size",
                str(_env_positive_int("BURMESE_OCR_SURYA_CTX_SIZE", DEFAULT_CTX_SIZE)),
                "-ngl",
                str(_env_positive_int("BURMESE_OCR_SURYA_NGL", DEFAULT_NGL)),
                "--parallel",
                "1",
                "--alias",
                MODEL_ALIAS,
            ]
            extra = os.environ.get("BURMESE_OCR_SURYA_EXTRA_ARGS", "").strip()
            if extra:
                try:
                    cmd.extend(shlex.split(extra))
                except ValueError:
                    log_fp.close()
                    raise RuntimeError("BURMESE_OCR_SURYA_EXTRA_ARGS is not valid shell syntax.") from None

            kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": log_fp,
                "stderr": subprocess.STDOUT,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                kwargs["start_new_session"] = True
            try:
                process = subprocess.Popen(cmd, **kwargs)
            except OSError as exc:
                log_fp.close()
                raise RuntimeError(f"Could not start llama-server: {_clean_error(exc)}") from exc

            self._process = process
            self._log_fp = log_fp
            self._log_path = log_path
            self._base_url = base_url

            deadline = time.monotonic() + max(5.0, float(startup_timeout))
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    tail = _tail_file(log_path)
                    self._stop_locked()
                    message = f"Surya llama-server exited during startup (code {process.returncode})."
                    if tail:
                        message += f" {tail}"
                    raise RuntimeError(message[:700])
                if _health_ok(base_url, timeout=1.0):
                    self._last_used = time.monotonic()
                    return base_url
                time.sleep(0.25)

            tail = _tail_file(log_path)
            self._stop_locked()
            message = (
                f"Surya llama-server did not become ready within {startup_timeout:g} seconds."
            )
            if tail:
                message += f" {tail}"
            raise RuntimeError(message[:700])

    def _stop_locked(self) -> None:
        process = self._process
        self._process = None
        self._base_url = None
        self._last_used = 0.0
        self._busy = 0
        if process is not None:
            if process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                    except OSError:
                        pass
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
        if self._log_fp is not None:
            try:
                self._log_fp.close()
            except OSError:
                pass
            self._log_fp = None

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def stop_if_idle(self, timeout: float | None = None) -> bool:
        """Stop the server if it has been idle longer than timeout."""
        wait = surya_idle_timeout() if timeout is None else float(timeout)
        with self._lock:
            if not _should_stop_idle(self, time.monotonic(), wait):
                return False
            self._stop_locked()
            return True


def _idle_monitor() -> None:
    """Unload the Surya llama-server after its idle timeout (frees VRAM)."""
    while not _IDLE_STOP.is_set():
        timeout = surya_idle_timeout()
        if timeout <= 0:
            _IDLE_STOP.wait(5.0)
            continue
        interval = max(0.5, min(IDLE_CHECK_INTERVAL, timeout / 2.0))
        if _IDLE_STOP.wait(interval):
            return
        server = _SERVER
        if server is None:
            continue
        try:
            if server.stop_if_idle(timeout):
                logger.info(
                    "Unloaded idle Surya llama-server after %.0f seconds without use (VRAM freed).",
                    timeout,
                )
        except Exception:
            logger.exception("Unexpected error while checking Surya idle timeout")


def _server() -> _LlamaServer:
    global _SERVER, _IDLE_THREAD
    with _SERVER_LOCK:
        if _SERVER is None:
            _SERVER = _LlamaServer()
        if _IDLE_THREAD is None or not _IDLE_THREAD.is_alive():
            _IDLE_STOP.clear()
            _IDLE_THREAD = threading.Thread(
                target=_idle_monitor,
                name="surya-idle-unloader",
                daemon=True,
            )
            _IDLE_THREAD.start()
        return _SERVER


def stop_idle_monitor() -> None:
    global _IDLE_THREAD
    _IDLE_STOP.set()
    thread = _IDLE_THREAD
    _IDLE_THREAD = None
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=1.0)


def shutdown() -> None:
    """Stop the background llama-server (called on app shutdown)."""
    global _SERVER, _PREDICTOR, _PREDICTOR_URL
    stop_idle_monitor()
    with _SERVER_LOCK:
        if _SERVER is not None:
            _SERVER.stop()
    with _PREDICTOR_LOCK:
        _PREDICTOR = None
        _PREDICTOR_URL = None


atexit.register(shutdown)


def _configure_surya(base_url: str, timeout: float) -> Any:
    os.environ["SURYA_INFERENCE_BACKEND"] = "llamacpp"
    os.environ["SURYA_INFERENCE_URL"] = f"{base_url}/v1"
    os.environ["SURYA_MODEL_CHECKPOINT"] = MODEL_ALIAS
    os.environ["SURYA_INFERENCE_PARALLEL"] = "1"
    os.environ["SURYA_INFERENCE_LOGPROBS"] = "False"
    os.environ["SURYA_DISABLE_TQDM"] = "True"
    os.environ["SURYA_INFERENCE_TIMEOUT_SECONDS"] = str(max(10.0, timeout))

    from surya.inference import SuryaInferenceManager
    from surya.recognition import RecognitionPredictor
    from surya.settings import settings as surya_settings

    surya_settings.SURYA_INFERENCE_BACKEND = "llamacpp"
    surya_settings.SURYA_INFERENCE_URL = f"{base_url}/v1"
    surya_settings.SURYA_MODEL_CHECKPOINT = MODEL_ALIAS
    surya_settings.SURYA_INFERENCE_PARALLEL = 1
    surya_settings.SURYA_INFERENCE_LOGPROBS = False
    surya_settings.DISABLE_TQDM = True
    surya_settings.SURYA_INFERENCE_TIMEOUT_SECONDS = max(10.0, float(timeout))
    surya_settings.SURYA_INFERENCE_STARTUP_TIMEOUT = 60.0
    surya_settings.SURYA_INFERENCE_KEEP_ALIVE = False

    global _PREDICTOR, _PREDICTOR_URL
    if _PREDICTOR is None or _PREDICTOR_URL != base_url:
        manager = SuryaInferenceManager(method="llamacpp")
        _PREDICTOR = RecognitionPredictor(manager)
        _PREDICTOR_URL = base_url
    return _PREDICTOR


def _render_page(page: pymupdf.Page, zoom: float) -> Image.Image:
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


def _html_to_text(raw_html: str) -> str:
    if not raw_html or not raw_html.strip():
        return ""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(raw_html, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for table in soup.find_all("table"):
        rows: list[str] = []
        for tr in table.find_all("tr"):
            cells = [
                " ".join(cell.get_text(" ", strip=True).split())
                for cell in tr.find_all(["th", "td"], recursive=False)
            ]
            if cells:
                rows.append(" | ".join(cells))
        table.replace_with("\n" + "\n".join(rows) + "\n")
    for tag in soup.find_all(
        ["p", "div", "li", "h1", "h2", "h3", "h4", "h5", "pre", "blockquote", "figcaption"]
    ):
        tag.append("\n")
    text = html_lib.unescape(soup.get_text())
    lines: list[str] = []
    blank = False
    for raw_line in text.splitlines():
        line = re.sub(r"[ \t\u00a0]+", " ", raw_line).strip()
        if not line:
            if lines and not blank:
                lines.append("")
            blank = True
            continue
        lines.append(line)
        blank = False
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def page_result_to_text(page_result: Any) -> str:
    blocks = sorted(
        getattr(page_result, "blocks", []) or [],
        key=lambda block: int(getattr(block, "reading_order", 0) or 0),
    )
    parts: list[str] = []
    for block in blocks:
        if getattr(block, "skipped", False):
            continue
        text = _html_to_text(getattr(block, "html", "") or "")
        if text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts).strip()


def ocr_page(
    page: pymupdf.Page,
    *,
    zoom: float = DEFAULT_ZOOM,
    timeout: float | None = None,
) -> str:
    """OCR one PDF page with Surya and return editable plain text."""
    info = inspect_engine()
    if not info.get("ready"):
        raise RuntimeError(
            "Surya OCR is not ready: " + " ".join(info.get("issues") or [])
        )
    page_timeout = float(timeout) if timeout and timeout > 0 else 300.0
    server = _server()
    server.begin_use()
    try:
        base_url = server.ensure_started(
            startup_timeout=min(DEFAULT_STARTUP_TIMEOUT, max(20.0, page_timeout))
        )
        image = _render_page(page, float(zoom))
        with _PREDICTOR_LOCK:
            predictor = _configure_surya(base_url, page_timeout)
            results = predictor([image], full_page=True)
        if not results:
            raise RuntimeError("Surya returned no result for this page.")
        page_result = results[0]
        blocks = list(getattr(page_result, "blocks", []) or [])
        if blocks and all(getattr(block, "error", False) for block in blocks):
            raise RuntimeError(
                "Surya could not read this page. Check data/logs/surya_llama_server.log."
            )
        if not blocks:
            try:
                from surya.common.blank import is_blank_region

                blank = bool(is_blank_region(image))
            except Exception:
                blank = False
            if not blank:
                raise RuntimeError(
                    "Surya returned no text for this page. Check data/logs/surya_llama_server.log."
                )
        return page_result_to_text(page_result)
    finally:
        server.end_use()
