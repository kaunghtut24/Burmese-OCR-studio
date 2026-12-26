"""Offline text-to-speech using amkyawdev/zero-onnx-myanmar.

The model package is self-contained under data/models/zero-onnx-myanmar and runs
on CPU with ONNX Runtime. This wrapper validates the downloaded voices, wires up
the bundled eSpeak library for mixed/English text, and returns 24 kHz mono WAV
audio ready for browser playback.
"""

from __future__ import annotations

import atexit
import gc
import importlib
import importlib.util
import io
import logging
import os
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
MODEL_REPO = "amkyawdev/zero-onnx-myanmar"
DEFAULT_VOICE = "Shoon"
SAMPLE_RATE = 24000
MAX_TEXT_CHARS = 30_000
DEFAULT_THREADS = 4
DEFAULT_IDLE_TIMEOUT = 300.0
IDLE_CHECK_INTERVAL = 15.0

logger = logging.getLogger("burmese_ocr.tts")

_LOAD_LOCK = threading.RLock()
_SYNTH_LOCK = threading.Lock()
_ZERO_RUN: Any = None
_ZERO_DIR: Path | None = None
_LAST_USED = 0.0
_IDLE_STOP = threading.Event()
_IDLE_THREAD: threading.Thread | None = None


class TTSError(Exception):
    """User-facing TTS error."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.status_code = status_code


def _data_dir() -> Path:
    raw = os.environ.get("BURMESE_OCR_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return (BASE_DIR / "data").resolve()


def model_dir() -> Path:
    raw = os.environ.get("BURMESE_OCR_TTS_MODEL_DIR", "").strip().strip('"')
    if raw:
        return Path(raw).expanduser().resolve()
    return _data_dir() / "models" / "zero-onnx-myanmar"


def _clean_error(exc: BaseException | str) -> str:
    text = " ".join(str(exc).split()) or exc.__class__.__name__
    return text[:600]


def tts_idle_timeout() -> float:
    """Seconds of inactivity before ONNX sessions are dropped (0 = never unload)."""
    raw = os.environ.get("BURMESE_OCR_TTS_IDLE_TIMEOUT", "").strip()
    if not raw:
        return DEFAULT_IDLE_TIMEOUT
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_IDLE_TIMEOUT


def _mark_tts_used() -> None:
    global _LAST_USED
    _LAST_USED = time.monotonic()


def _clear_tts_locked() -> None:
    """Drop Zero ONNX sessions and runner module; safe to call repeatedly."""
    global _ZERO_RUN, _ZERO_DIR
    zero_run = _ZERO_RUN
    _ZERO_RUN = None
    _ZERO_DIR = None
    if zero_run is not None:
        clear = getattr(zero_run, "clear_sessions", None)
        if callable(clear):
            try:
                clear()
            except Exception:
                pass
    try:
        import frontend.english as zero_english

        zero_english._g2p = None
    except Exception:
        pass
    gc.collect()


def unload_tts() -> bool:
    """Immediately unload cached ONNX sessions (frees RAM)."""
    with _SYNTH_LOCK:
        had_sessions = _ZERO_RUN is not None
        with _LOAD_LOCK:
            _clear_tts_locked()
        return had_sessions


def unload_tts_if_idle(timeout: float | None = None) -> bool:
    """Unload TTS sessions after the configured idle timeout."""
    wait = tts_idle_timeout() if timeout is None else float(timeout)
    if wait <= 0:
        return False
    with _SYNTH_LOCK:
        if _ZERO_RUN is None or time.monotonic() - _LAST_USED <= wait:
            return False
        with _LOAD_LOCK:
            if _ZERO_RUN is None or time.monotonic() - _LAST_USED <= wait:
                return False
            _clear_tts_locked()
            return True


def _tts_idle_monitor() -> None:
    while not _IDLE_STOP.is_set():
        timeout = tts_idle_timeout()
        if timeout <= 0:
            _IDLE_STOP.wait(5.0)
            continue
        interval = max(0.5, min(IDLE_CHECK_INTERVAL, timeout / 2.0))
        if _IDLE_STOP.wait(interval):
            return
        try:
            if unload_tts_if_idle(timeout):
                logger.info(
                    "Unloaded idle Zero ONNX TTS sessions after %.0f seconds without use (RAM freed).",
                    timeout,
                )
        except Exception:
            logger.exception("Unexpected error while checking TTS idle timeout")


def _ensure_idle_monitor() -> None:
    global _IDLE_THREAD
    with _LOAD_LOCK:
        if _IDLE_THREAD is None or not _IDLE_THREAD.is_alive():
            _IDLE_STOP.clear()
            _IDLE_THREAD = threading.Thread(
                target=_tts_idle_monitor,
                name="tts-idle-unloader",
                daemon=True,
            )
            _IDLE_THREAD.start()


def stop_idle_monitor() -> None:
    global _IDLE_THREAD
    _IDLE_STOP.set()
    thread = _IDLE_THREAD
    _IDLE_THREAD = None
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=1.0)


def shutdown() -> None:
    stop_idle_monitor()
    unload_tts()


atexit.register(shutdown)


def _voice_ready(folder: Path) -> bool:
    return all(
        (folder / name).is_file()
        for name in ("encoder.onnx", "decoder.onnx", "voice.json")
    )


def available_voices(folder: Path | None = None) -> list[str]:
    root = folder or model_dir()
    if not root.is_dir():
        return []
    names: list[str] = []
    manifest = root / "manifest.json"
    if manifest.is_file():
        try:
            import json

            data = json.loads(manifest.read_text(encoding="utf-8"))
            raw_voices = data.get("voices") if isinstance(data, dict) else None
            if isinstance(raw_voices, list):
                names = [str(item) for item in raw_voices if isinstance(item, str)]
        except (OSError, ValueError):
            names = []
    if not names:
        names = sorted(
            path.parent.name for path in root.glob("*/voice.json")
        )
    result: list[str] = []
    for name in names:
        if name not in result and _voice_ready(root / name):
            result.append(name)
    return result


def _english_dependencies_ready() -> bool:
    return all(
        importlib.util.find_spec(name) is not None
        for name in ("misaki", "phonemizer", "espeakng_loader")
    )


def inspect_engine() -> dict[str, Any]:
    """Report whether the Zero ONNX model, runtime and voices are usable."""
    issues: list[str] = []
    warnings: list[str] = []
    root = model_dir()

    for module_name, install_name in (("onnxruntime", "onnxruntime"), ("numpy", "numpy")):
        if importlib.util.find_spec(module_name) is None:
            issues.append(
                f"TTS dependency {install_name!r} is missing. "
                "Run: python -m pip install -r requirements-tts.txt"
            )

    voices = available_voices(root)
    if not root.is_dir() or not voices:
        issues.append(
            "Zero ONNX TTS model files are missing. Download "
            f"{MODEL_REPO} into {root}."
        )

    english_ready = _english_dependencies_ready()
    if not english_ready:
        warnings.append(
            "English and mixed-language text needs misaki, phonemizer-fork and "
            "espeakng-loader. Run: python -m pip install -r requirements-tts.txt"
        )

    ready = not issues
    default_voice = DEFAULT_VOICE if DEFAULT_VOICE in voices else (voices[0] if voices else "")
    return {
        "id": "zero-onnx",
        "name": "Zero ONNX (Burmese + English)",
        "ready": ready,
        "voices": voices,
        "default_voice": default_voice,
        "model_dir": str(root),
        "repo": MODEL_REPO,
        "license": "Apache-2.0",
        "sample_rate": SAMPLE_RATE,
        "english_ready": english_ready,
        "max_text_chars": MAX_TEXT_CHARS,
        "sessions_loaded": _ZERO_RUN is not None,
        "idle_timeout_seconds": tts_idle_timeout(),
        "issues": issues,
        "warnings": warnings,
    }


def _configure_espeak() -> None:
    """Point phonemizer at the eSpeak NG library bundled by espeakng-loader."""
    try:
        import espeakng_loader
        from phonemizer.backend.espeak.wrapper import EspeakWrapper

        library = espeakng_loader.get_library_path()
        data = espeakng_loader.get_data_path()
        try:
            espeakng_loader.make_library_available()
        except Exception:
            pass
        EspeakWrapper.set_library(library)
        EspeakWrapper.set_data_path(data)
        os.environ.setdefault("ESPEAK_DATA_PATH", data)
    except Exception:
        # Burmese-only synthesis does not need the English G2P backend.
        pass


def _load_zero_run(root: Path) -> Any:
    global _ZERO_RUN, _ZERO_DIR
    with _LOAD_LOCK:
        if _ZERO_RUN is not None and _ZERO_DIR == root:
            return _ZERO_RUN

        _configure_espeak()
        root_text = str(root)
        if root_text not in sys.path:
            sys.path.insert(0, root_text)
        run_path = root / "run.py"
        if not run_path.is_file():
            raise TTSError(f"Zero ONNX runner is missing: {run_path}", 503)
        spec = importlib.util.spec_from_file_location("zero_onnx_run", run_path)
        if spec is None or spec.loader is None:
            raise TTSError("Could not load the Zero ONNX runner.", 503)
        module = importlib.util.module_from_spec(spec)
        sys.modules["zero_onnx_run"] = module
        spec.loader.exec_module(module)

        # misaki 0.7.x returns a plain phoneme string while newer versions
        # return (phonemes, tokens); adapt either shape for the bundled frontend.
        try:
            import frontend.english as zero_english
            from misaki import espeak as misaki_espeak

            holder: list[Any] = [None]

            def compat_g2p(text: str):
                if holder[0] is None:
                    holder[0] = misaki_espeak.EspeakG2P(language="en-us")
                result = holder[0](text)
                if isinstance(result, tuple):
                    return result
                return result, None

            zero_english._g2p = compat_g2p
        except Exception:
            pass

        _ZERO_RUN = module
        _ZERO_DIR = root
        _ensure_idle_monitor()
        return module


def _wav_bytes(audio: Any) -> bytes:
    import numpy as np

    samples = np.clip(np.asarray(audio, dtype="float32"), -1.0, 1.0)
    pcm = (samples * 32767).astype("<i2").tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        handle.writeframes(pcm)
    return buffer.getvalue()


def synthesize(text: str, voice: str | None = None) -> bytes:
    """Synthesize Burmese/English text and return a 24 kHz mono WAV."""
    if not isinstance(text, str):
        raise TTSError("Text to speak must be a string.", 400)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u200b", "")
    text = text.strip()
    if not text:
        raise TTSError("There is no text on this page to read aloud.", 400)
    if len(text) > MAX_TEXT_CHARS:
        raise TTSError(
            f"This page has too much text to speak at once ({len(text):,} characters; "
            f"the limit is {MAX_TEXT_CHARS:,}).",
            400,
        )

    info = inspect_engine()
    if not info.get("ready"):
        raise TTSError(
            "Text-to-speech is not ready: " + " ".join(info.get("issues") or []),
            503,
        )
    voices = info.get("voices") or []
    chosen = (voice or info.get("default_voice") or "").strip()
    if not chosen:
        chosen = voices[0]
    if chosen not in voices:
        lowered = {name.lower(): name for name in voices}
        chosen = lowered.get(chosen.lower(), "")
    if not chosen:
        raise TTSError(
            "Unknown voice. Available voices: " + ", ".join(voices) + ".",
            400,
        )

    root = model_dir()
    with _SYNTH_LOCK:
        _mark_tts_used()
        try:
            try:
                zero_run = _load_zero_run(root)
                audio = zero_run.synthesize_voice(
                    chosen,
                    text,
                    model_dir=root,
                    threads=DEFAULT_THREADS,
                )
            except TTSError:
                raise
            except ValueError as exc:
                raise TTSError(_clean_error(exc), 400) from exc
            except RuntimeError as exc:
                message = _clean_error(exc)
                if "misaki" in message.lower() or "english g2p" in message.lower():
                    raise TTSError(
                        "English/mixed text-to-speech needs the eSpeak G2P packages. "
                        "Run: python -m pip install -r requirements-tts.txt",
                        503,
                    ) from exc
                raise TTSError(f"Text-to-speech failed: {message}", 502) from exc
            except Exception as exc:
                raise TTSError(f"Text-to-speech failed: {_clean_error(exc)}", 502) from exc
            try:
                return _wav_bytes(audio)
            except Exception as exc:
                raise TTSError(
                    f"Could not encode speech audio: {_clean_error(exc)}", 500
                ) from exc
        finally:
            _mark_tts_used()
