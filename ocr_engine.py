"""Tesseract engine helpers for the local Burmese OCR web app.

The PDF -> image -> Tesseract pipeline and the default settings mirror
https://github.com/yethihahtwe/BurmeseOCR (MIT).  The original script hard-codes
a Linux tessdata path; this module finds Tesseract and its language data on
Windows, macOS and Linux so the web app works without manual edits.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pymupdf
import pytesseract
from PIL import Image

DEFAULT_LANGUAGES = "mya+eng"
DEFAULT_PSM = 6
DEFAULT_ZOOM = 3
ALLOWED_PSM = (3, 4, 6, 11)
ALLOWED_ZOOM = (2, 3, 4)
LANGUAGES_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\+[a-z][a-z0-9_]*)*$")

_TESSERACT_ENV_VAR = "TESSERACT_CMD"
_SETUP_LOCK = threading.RLock()


def _is_windows() -> bool:
    return sys.platform == "win32"


def _hidden_process_kwargs() -> dict[str, Any]:
    if _is_windows():
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def find_tesseract() -> str | None:
    """Return the Tesseract executable path, honouring TESSERACT_CMD first."""
    override = os.environ.get(_TESSERACT_ENV_VAR, "").strip().strip('"')
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(override)
        if resolved:
            return resolved

    found = shutil.which("tesseract")
    if found:
        return found

    home = Path.home()
    candidates: list[Path] = []
    if _is_windows():
        for env_name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env_name)
            if not base:
                continue
            candidates.extend(
                [
                    Path(base) / "Tesseract-OCR" / "tesseract.exe",
                    Path(base) / "Programs" / "Tesseract-OCR" / "tesseract.exe",
                ]
            )
        candidates.extend(
            [
                home / "scoop" / "shims" / "tesseract.exe",
                home / "scoop" / "apps" / "tesseract" / "current" / "tesseract.exe",
                Path(os.environ.get("ProgramData", r"C:\ProgramData"))
                / "chocolatey"
                / "bin"
                / "tesseract.exe",
            ]
        )
    else:
        candidates.extend(
            [
                Path("/opt/homebrew/bin/tesseract"),
                Path("/usr/local/bin/tesseract"),
                Path("/usr/bin/tesseract"),
            ]
        )

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _absolute_key(path: Path) -> str:
    try:
        return str(path.resolve()).lower()
    except OSError:
        return str(path).lower()


def _candidate_tessdata_dirs(executable: str | None) -> list[Path]:
    """Collect likely tessdata directories, in rough order of preference."""
    raw_candidates: list[Path] = []

    def add(path: str | os.PathLike[str] | None) -> None:
        if not path:
            return
        p = Path(path).expanduser()
        if _is_windows():
            p = Path(os.path.expandvars(str(p)))
        raw_candidates.append(p)
        raw_candidates.append(p / "tessdata")

    env_data = os.environ.get("TESSDATA_PREFIX", "").strip().strip('"')
    add(env_data)

    home = Path.home()
    if _is_windows():
        if executable:
            exe = Path(executable)
            add(exe.parent / "tessdata")
            add(exe.parent.parent / "share" / "tessdata")
            add(exe.parent.parent / "tessdata")
        for env_name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(env_name)
            if not base:
                continue
            add(Path(base) / "Tesseract-OCR" / "tessdata")
            add(Path(base) / "Programs" / "Tesseract-OCR" / "tessdata")
        scoop_langs = home / "scoop" / "apps" / "tesseract-languages" / "current"
        add(scoop_langs)
        add(home / "scoop" / "apps" / "tesseract" / "current" / "tessdata")
        add(home / "scoop" / "persist" / "tesseract" / "tessdata")
        add(
            Path(os.environ.get("ProgramData", r"C:\ProgramData"))
            / "chocolatey"
            / "lib"
            / "tesseract"
            / "tools"
            / "tessdata"
        )
    else:
        if executable:
            exe = Path(executable)
            add(exe.parent / "tessdata")
            add(exe.parent.parent / "share" / "tessdata")
            add(exe.parent.parent / "share" / "tesseract-ocr" / "5" / "tessdata")
        for path in (
            "/opt/homebrew/share/tessdata",
            "/usr/local/share/tessdata",
            "/usr/share/tesseract-ocr/5/tessdata",
            "/usr/share/tesseract-ocr/4.00/tessdata",
            "/usr/share/tessdata",
            "/usr/share/tesseract/tessdata",
        ):
            add(path)
        for pattern in (
            "/opt/homebrew/Cellar/tesseract/*/share/tessdata",
            "/usr/local/Cellar/tesseract/*/share/tessdata",
        ):
            for match in sorted(Path("/").glob(pattern.lstrip("/")), reverse=True):
                add(match)

    result: list[Path] = []
    seen: set[str] = set()
    for candidate in raw_candidates:
        if not candidate.is_dir():
            continue
        try:
            if not any(candidate.glob("*.traineddata")):
                continue
        except OSError:
            continue
        key = _absolute_key(candidate)
        if key not in seen:
            seen.add(key)
            result.append(candidate)
    return result


def _run_capture(
    args: list[str], *, timeout: float = 15, env: dict[str, str] | None = None
) -> tuple[int, str, str]:
    """Run a command and return (returncode, combined_output, error_note)."""
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            **_hidden_process_kwargs(),
        )
    except subprocess.TimeoutExpired:
        return 124, "", "The command timed out."
    except OSError as exc:
        return 1, "", str(exc)
    return completed.returncode, (completed.stdout or "") + "\n" + (completed.stderr or ""), ""


def _parse_langs(output: str) -> list[str]:
    langs: list[str] = []
    after_header = False
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        lower = line.lower()
        if lower.startswith("list of available languages"):
            after_header = True
            continue
        if "tesseract" in lower and "error" in lower:
            continue
        if re.fullmatch(r"[A-Za-z0-9_]+", line) and (after_header or line not in {"tesseract"}):
            if line not in langs:
                langs.append(line)
    return sorted(langs)


def list_languages(executable: str, tessdata_dir: Path | str) -> list[str]:
    env = os.environ.copy()
    env["TESSDATA_PREFIX"] = str(tessdata_dir)
    _, output, _ = _run_capture([executable, "--list-langs"], env=env)
    return _parse_langs(output)


def inspect_engine() -> dict[str, Any]:
    """Report whether Tesseract and Burmese/English data are usable right now."""
    executable = find_tesseract()
    issues: list[str] = []
    warnings: list[str] = []
    version: str | None = None
    tessdata_dir: str | None = None
    languages: list[str] = []

    if executable:
        _, version_output, version_error = _run_capture(
            [executable, "--version"], timeout=10
        )
        lines = [line.strip() for line in version_output.splitlines() if line.strip()]
        if lines:
            version = lines[0]
            if version.lower().startswith("tesseract"):
                version = version[9:].strip() or version
        elif version_error:
            issues.append(f"Tesseract was found but could not be started: {version_error}")
    else:
        issues.append(
            "Tesseract OCR was not found. Install it and the Burmese language data, "
            "then recheck."
        )

    candidates = _candidate_tessdata_dirs(executable) if executable else []
    first: tuple[Path, list[str]] | None = None
    best: tuple[Path, list[str]] | None = None
    best_score = -1

    for candidate in candidates:
        assert executable is not None
        found = list_languages(executable, candidate)
        if not found:
            continue
        if first is None:
            first = (candidate, found)
        score = int("mya" in found) * 2 + int("eng" in found)
        if score > best_score:
            best = (candidate, found)
            best_score = score
        if "mya" in found and "eng" in found:
            break

    chosen = best or first
    if chosen is not None:
        tessdata_dir = str(chosen[0])
        languages = chosen[1]

    has_burmese = "mya" in languages
    has_english = "eng" in languages

    if executable and chosen is None:
        issues.append(
            "No Tesseract language data (*.traineddata) was found. Install the "
            "Burmese and English language packs."
        )
    elif executable and not has_burmese:
        issues.append(
            "Burmese language data (mya.traineddata) is missing. Install the "
            "Burmese language pack and recheck."
        )
    if has_burmese and not has_english:
        warnings.append(
            "English language data (eng.traineddata) is missing; only Burmese-only "
            "OCR is available."
        )

    ready = bool(executable and has_burmese)
    if has_burmese and has_english:
        default_languages = "mya+eng"
    elif has_burmese:
        default_languages = "mya"
    elif has_english:
        default_languages = "eng"
    else:
        default_languages = DEFAULT_LANGUAGES

    available_combos: list[str] = []
    if has_burmese and has_english:
        available_combos.append("mya+eng")
    if has_burmese:
        available_combos.append("mya")
    if has_english:
        available_combos.append("eng")

    return {
        "ready": ready,
        "tesseract": {
            "available": bool(executable),
            "path": executable,
            "version": version,
        },
        "tessdata": {
            "dir": tessdata_dir,
            "languages": languages,
            "has_burmese": has_burmese,
            "has_english": has_english,
        },
        "defaults": {
            "languages": default_languages,
            "psm": DEFAULT_PSM,
            "zoom": DEFAULT_ZOOM,
            "cleanup": True,
        },
        "allowed": {
            "languages": available_combos,
            "psm": list(ALLOWED_PSM),
            "zoom": list(ALLOWED_ZOOM),
        },
        "issues": issues,
        "warnings": warnings,
        "env": {"tesseract_cmd": _TESSERACT_ENV_VAR, "tessdata_prefix": "TESSDATA_PREFIX"},
    }


def configure_engine(engine: dict[str, Any]) -> None:
    """Point pytesseract at the detected executable and language directory."""
    executable = (engine.get("tesseract") or {}).get("path")
    tessdata_dir = (engine.get("tessdata") or {}).get("dir")
    if not executable or not tessdata_dir:
        raise RuntimeError("Tesseract or its language data is not available.")
    with _SETUP_LOCK:
        os.environ["TESSDATA_PREFIX"] = tessdata_dir
        pytesseract.pytesseract.tesseract_cmd = executable


def clean_ocr_text(text: str) -> str:
    """Apply the text clean-up rules from the upstream BurmeseOCR script."""
    text = text.replace("|", "I")
    text = text.replace("\u1040", "0")
    text = text.replace("\u101e\u103a", "\u102c")
    text = text.replace("\n\n", "\n")
    return text.strip()


def page_to_image(page: pymupdf.Page, zoom: float) -> Image.Image:
    """Render one PDF page to a grayscale PIL image, like the upstream script."""
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    return image.convert("L")


def ocr_page(
    page: pymupdf.Page,
    *,
    languages: str = DEFAULT_LANGUAGES,
    psm: int = DEFAULT_PSM,
    zoom: float = DEFAULT_ZOOM,
    cleanup: bool = True,
    timeout: float | None = None,
) -> str:
    """OCR one page using the upstream engine flags (OEM 3, PSM 6 by default)."""
    image = page_to_image(page, zoom)
    config = f"--oem 3 --psm {int(psm)} -l {languages}"
    text = pytesseract.image_to_string(
        image, config=config, timeout=timeout if timeout and timeout > 0 else 0
    )
    return clean_ocr_text(text) if cleanup else text.strip()


def ocr_image_bytes(image_bytes: bytes, **kwargs: Any) -> str:
    """Small helper useful for tests and experiments."""
    image = Image.open(io.BytesIO(image_bytes)).convert("L")
    config = (
        f"--oem 3 --psm {int(kwargs.get('psm', DEFAULT_PSM))} "
        f"-l {kwargs.get('languages', DEFAULT_LANGUAGES)}"
    )
    return pytesseract.image_to_string(image, config=config)
