"""API tests for the local Burmese OCR web app.

Run from burmese-ocr-web with:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM_PDF = ROOT / "tests" / "fixtures" / "test.pdf"
if not UPSTREAM_PDF.is_file():
    UPSTREAM_PDF = ROOT.parent / "burmese-ocr-upstream" / "test.pdf"
TMP_DATA_DIR = Path(tempfile.mkdtemp(prefix="burmese-ocr-web-tests-"))
os.environ["BURMESE_OCR_DATA_DIR"] = str(TMP_DATA_DIR)
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import app as application  # noqa: E402
import pymupdf  # noqa: E402
from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402


class FakeAIProvider:
    """Small OpenAI-compatible server used to exercise the AI layer over HTTP."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.models = ["fake-burmese-model", "fake-large"]
        self.corrected = "မြန်မာ စာသား corrected text."
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002 - silence test server
                return

            def _json(self, status_code: int, payload: dict) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _record(self, method: str, body=None) -> None:
                provider.requests.append(
                    {
                        "method": method,
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "body": body,
                    }
                )

            def do_GET(self) -> None:  # noqa: N802
                self._record("GET")
                if self.path == "/v1/models":
                    self._json(
                        200,
                        {
                            "object": "list",
                            "data": [{"id": model_id} for model_id in provider.models],
                        },
                    )
                else:
                    self._json(404, {"error": {"message": "unknown path"}})

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else None
                except (UnicodeDecodeError, json.JSONDecodeError):
                    body = None
                self._record("POST", body)
                if self.path != "/v1/chat/completions":
                    self._json(404, {"error": {"message": "unknown path"}})
                    return
                if self.headers.get("Authorization") == "Bearer sk-wrong":
                    self._json(
                        401,
                        {"error": {"message": "Incorrect API key provided."}},
                    )
                    return
                if isinstance(body, dict) and body.get("model") == "missing-model":
                    self._json(
                        404,
                        {"error": {"message": "The model does not exist."}},
                    )
                    return
                if (
                    isinstance(body, dict)
                    and body.get("model") == "no-reasoning-param"
                    and "reasoning_effort" in body
                ):
                    self._json(
                        400,
                        {
                            "error": {
                                "message": "Unrecognized request argument supplied: reasoning_effort"
                            }
                        },
                    )
                    return
                if isinstance(body, dict) and body.get("model") == "reasoning-only":
                    self._json(
                        200,
                        {
                            "id": "chatcmpl-fake-reasoning",
                            "object": "chat.completion",
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {
                                        "role": "assistant",
                                        "content": "",
                                        "reasoning_content": "Thinking about the text...",
                                    },
                                    "finish_reason": "length",
                                }
                            ],
                        },
                    )
                    return
                content = (
                    "  <think>hidden chain of thought</think>\n"
                    "```text\n" + provider.corrected + "\n```\n"
                )
                self._json(
                    200,
                    {
                        "id": "chatcmpl-fake",
                        "object": "chat.completion",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": content},
                                "finish_reason": "stop",
                            }
                        ],
                    },
                )

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self._server.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def __enter__(self) -> "FakeAIProvider":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


class AIAndExportApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(application.app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.__exit__(None, None, None)

    def setUp(self) -> None:
        self.settings_path = application.ai_client.AISettingsStore(application.DATA_DIR).path
        self.settings_path.unlink(missing_ok=True)
        self._saved_ai_env = {
            key: os.environ.pop(key)
            for key in list(os.environ)
            if key.startswith("BURMESE_OCR_AI_")
        }

    def tearDown(self) -> None:
        self.settings_path.unlink(missing_ok=True)
        os.environ.update(self._saved_ai_env)

    def test_ai_settings_defaults_validation_and_masking(self) -> None:
        initial = self.client.get("/api/ai/settings")
        self.assertEqual(initial.status_code, 200)
        data = initial.json()
        self.assertFalse(data["configured"])
        self.assertFalse(data["has_api_key"])
        self.assertEqual(data["base_url"], "")
        self.assertEqual(data["model"], "")
        self.assertEqual(data["reasoning_effort"], "auto")
        self.assertNotIn("api_key", data)
        self.assertTrue(data["instruction"])

        bad_url = self.client.put(
            "/api/ai/settings",
            json={"base_url": "ftp://example.com/v1", "model": "x"},
        )
        self.assertEqual(bad_url.status_code, 400)
        self.assertIn("http://", bad_url.json()["detail"])

        lone_url = self.client.put(
            "/api/ai/settings", json={"base_url": "https://api.openai.com/v1"}
        )
        self.assertEqual(lone_url.status_code, 400)
        self.assertIn("model", lone_url.json()["detail"].lower())

        bad_temp = self.client.put(
            "/api/ai/settings",
            json={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o-mini",
                "temperature": 9,
            },
        )
        self.assertEqual(bad_temp.status_code, 400)

        bad_timeout = self.client.put(
            "/api/ai/settings",
            json={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o-mini",
                "timeout_seconds": 1,
            },
        )
        self.assertEqual(bad_timeout.status_code, 400)

        bad_reasoning = self.client.put(
            "/api/ai/settings",
            json={"reasoning_effort": "extreme"},
        )
        self.assertEqual(bad_reasoning.status_code, 400)
        self.assertIn("Reasoning effort", bad_reasoning.json()["detail"])

        long_instruction = self.client.put(
            "/api/ai/settings",
            json={"instruction": "x" * (application.ai_client.MAX_INSTRUCTION_CHARS + 1)},
        )
        self.assertEqual(long_instruction.status_code, 400)

        secret = "sk-test-secret-1234"
        saved = self.client.put(
            "/api/ai/settings",
            json={
                "base_url": "https://api.openai.com/v1/chat/completions",
                "model": "gpt-4o-mini",
                "api_key": secret,
                "temperature": 0.15,
                "timeout_seconds": 45,
                "reasoning_effort": "low",
                "instruction": "Fix only clear OCR mistakes.",
            },
        )
        self.assertEqual(saved.status_code, 200)
        saved_data = saved.json()
        self.assertEqual(saved_data["base_url"], "https://api.openai.com/v1")
        self.assertTrue(saved_data["configured"])
        self.assertTrue(saved_data["has_api_key"])
        self.assertEqual(saved_data["api_key_hint"], "••••1234")
        self.assertEqual(saved_data["temperature"], 0.15)
        self.assertEqual(saved_data["timeout_seconds"], 45)
        self.assertEqual(saved_data["reasoning_effort"], "low")
        self.assertEqual(saved_data["instruction"], "Fix only clear OCR mistakes.")
        self.assertNotIn(secret, saved.text)
        self.assertNotIn("api_key", saved_data)

        fetched = self.client.get("/api/ai/settings")
        self.assertNotIn(secret, fetched.text)
        self.assertTrue(fetched.json()["has_api_key"])
        self.assertEqual(fetched.json()["reasoning_effort"], "low")

        cleared = self.client.put(
            "/api/ai/settings",
            json={"clear_api_key": True, "base_url": "", "model": ""},
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertFalse(cleared.json()["configured"])
        self.assertFalse(cleared.json()["has_api_key"])
        self.assertNotIn(secret, self.settings_path.read_text(encoding="utf-8"))

    def test_local_reasoning_effort_defaults_off_unless_chosen(self) -> None:
        # Legacy settings without reasoning_effort default local providers to off.
        self.settings_path.write_text(
            json.dumps(
                {
                    "base_url": "http://192.168.1.50:1234/v1",
                    "model": "gemma-4-12b-it@q4_k_m",
                    "api_key": "",
                }
            ),
            encoding="utf-8",
        )
        legacy = self.client.get("/api/ai/settings").json()
        self.assertEqual(legacy["reasoning_effort"], "none")

        # A new local configuration without the field also gets reasoning off.
        self.settings_path.unlink(missing_ok=True)
        local = self.client.put(
            "/api/ai/settings",
            json={
                "base_url": "http://127.0.0.1:1234/v1",
                "model": "local-model",
            },
        )
        self.assertEqual(local.status_code, 200)
        self.assertEqual(local.json()["reasoning_effort"], "none")

        # An explicit choice is respected and saved.
        explicit = self.client.put(
            "/api/ai/settings", json={"reasoning_effort": "auto"}
        )
        self.assertEqual(explicit.status_code, 200)
        self.assertEqual(explicit.json()["reasoning_effort"], "auto")
        self.assertEqual(
            self.client.get("/api/ai/settings").json()["reasoning_effort"], "auto"
        )

    def test_ai_connection_refine_and_errors_with_fake_provider(self) -> None:
        with FakeAIProvider() as provider:
            saved = self.client.put(
                "/api/ai/settings",
                json={
                    "base_url": provider.base_url,  # host-only gets /v1 appended
                    "api_key": "sk-test-secret-1234",
                    "model": "fake-burmese-model",
                    "temperature": 0.2,
                    "timeout_seconds": 30,
                    "instruction": "Default: fix OCR errors.",
                },
            )
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()["base_url"], provider.base_url + "/v1")
            self.assertTrue(saved.json()["has_api_key"])

            tested = self.client.post("/api/ai/test", json={})
            self.assertEqual(tested.status_code, 200)
            test_data = tested.json()
            self.assertTrue(test_data["ok"])
            self.assertEqual(test_data["count"], 2)
            self.assertEqual(test_data["models"], provider.models)
            self.assertTrue(test_data["model_available"])
            self.assertIn("Connected", test_data["message"])
            self.assertEqual(provider.requests[-1]["path"], "/v1/models")
            self.assertEqual(
                provider.requests[-1]["auth"], "Bearer sk-test-secret-1234"
            )

            # A saved key is not silently sent when testing a different origin.
            with FakeAIProvider() as other:
                other_test = self.client.post(
                    "/api/ai/test",
                    json={"base_url": other.base_url, "model": "fake-burmese-model"},
                )
                self.assertEqual(other_test.status_code, 200)
                self.assertTrue(other_test.json()["model_available"])
                self.assertEqual(other.requests[-1]["path"], "/v1/models")
                self.assertIsNone(other.requests[-1]["auth"])

                # Changing the provider host and saving without a new key clears it.
                moved = self.client.put(
                    "/api/ai/settings",
                    json={"base_url": other.base_url, "model": "fake-burmese-model"},
                )
                self.assertEqual(moved.status_code, 200)
                self.assertFalse(moved.json()["has_api_key"])
                self.assertNotIn("sk-test-secret-1234", self.settings_path.read_text(encoding="utf-8"))

                # Wrong key on the new provider produces a friendly 502 and no leak.
                self.client.put(
                    "/api/ai/settings",
                    json={"api_key": "sk-wrong", "model": "fake-burmese-model"},
                )
                rejected = self.client.post(
                    "/api/ai/refine", json={"text": "some OCR text"}
                )
                self.assertEqual(rejected.status_code, 502)
                self.assertIn("rejected the API key", rejected.json()["detail"])
                self.assertNotIn("sk-wrong", rejected.text)

                self.client.put(
                    "/api/ai/settings",
                    json={"api_key": "sk-test-secret-1234", "model": "fake-burmese-model"},
                )
                missing = self.client.put(
                    "/api/ai/settings", json={"model": "missing-model"}
                )
                self.assertEqual(missing.status_code, 200)
                not_found = self.client.post(
                    "/api/ai/refine", json={"text": "some OCR text"}
                )
                self.assertEqual(not_found.status_code, 502)
                self.assertIn("404", not_found.json()["detail"])
                self.assertIn("model name", not_found.json()["detail"])

                # Point back at the first fake provider for the refinement test.
                back = self.client.put(
                    "/api/ai/settings",
                    json={
                        "base_url": provider.base_url,
                        "model": "fake-burmese-model",
                        "api_key": "sk-test-secret-1234",
                        "temperature": 0.2,
                        "timeout_seconds": 30,
                    },
                )
                self.assertEqual(back.status_code, 200)

            source_text = "မြန်မာ စာသား corrected text."
            provider.corrected = "မြန်မာ စာသား corrected text!"
            refined = self.client.post(
                "/api/ai/refine",
                json={"text": source_text, "instruction": "Fix punctuation only."},
            )
            self.assertEqual(refined.status_code, 200, refined.text)
            refined_data = refined.json()
            self.assertEqual(refined_data["text"], "မြန်မာ စာသား corrected text!")
            self.assertEqual(refined_data["model"], "fake-burmese-model")
            self.assertEqual(refined_data["characters_before"], len(source_text))
            self.assertEqual(
                refined_data["characters_after"], len(refined_data["text"])
            )
            self.assertIsInstance(refined_data["duration_ms"], int)
            request = provider.requests[-1]
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertEqual(request["auth"], "Bearer sk-test-secret-1234")
            body = request["body"]
            self.assertEqual(body["model"], "fake-burmese-model")
            self.assertEqual(body["temperature"], 0.2)
            self.assertFalse(body["stream"])
            # Localhost providers default to reasoning disabled.
            self.assertEqual(body["reasoning_effort"], "none")
            self.assertEqual(len(body["messages"]), 2)
            self.assertIn("Burmese", body["messages"][0]["content"])
            user_message = body["messages"][1]["content"]
            self.assertIn("Fix punctuation only.", user_message)
            self.assertIn(source_text, user_message)
            self.assertNotIn("sk-test-secret-1234", json.dumps(body))

            empty = self.client.post("/api/ai/refine", json={"text": "   \n"})
            self.assertEqual(empty.status_code, 400)
            too_long = self.client.post(
                "/api/ai/refine",
                json={"text": "x" * (application.ai_client.MAX_TEXT_CHARS + 1)},
            )
            self.assertEqual(too_long.status_code, 400)
            self.assertIn("too much text", too_long.json()["detail"])

            # Automatic omits reasoning_effort for providers that reject it.
            self.client.put("/api/ai/settings", json={"reasoning_effort": "auto"})
            automatic = self.client.post(
                "/api/ai/refine", json={"text": "some OCR text"}
            )
            self.assertEqual(automatic.status_code, 200, automatic.text)
            self.assertNotIn("reasoning_effort", provider.requests[-1]["body"])

            # Explicit reasoning_effort is sent; unsupported providers get a retry.
            self.client.put(
                "/api/ai/settings",
                json={"model": "no-reasoning-param", "reasoning_effort": "none"},
            )
            before = len(provider.requests)
            retried = self.client.post(
                "/api/ai/refine", json={"text": "some OCR text"}
            )
            self.assertEqual(retried.status_code, 200, retried.text)
            attempts = provider.requests[before:]
            self.assertEqual(len(attempts), 2)
            self.assertEqual(attempts[0]["body"]["reasoning_effort"], "none")
            self.assertNotIn("reasoning_effort", attempts[1]["body"])

            # A model that only emits hidden reasoning gets a clear hint.
            self.client.put(
                "/api/ai/settings",
                json={"model": "reasoning-only", "reasoning_effort": "none"},
            )
            reasoning_only = self.client.post(
                "/api/ai/refine", json={"text": "some OCR text"}
            )
            self.assertEqual(reasoning_only.status_code, 502)
            self.assertIn("hidden reasoning", reasoning_only.json()["detail"])
            self.assertIn("Reasoning effort to Off", reasoning_only.json()["detail"])

            disconnected = self.client.put(
                "/api/ai/settings",
                json={"base_url": "", "model": "", "clear_api_key": True},
            )
            self.assertEqual(disconnected.status_code, 200)
            self.assertFalse(disconnected.json()["configured"])
            not_configured = self.client.post(
                "/api/ai/refine", json={"text": "some text"}
            )
            self.assertEqual(not_configured.status_code, 400)
            self.assertIn("Connect an AI provider", not_configured.json()["detail"])

    def test_formatted_pdf_and_docx_exports(self) -> None:
        pages = [
            {
                "page": 1,
                "text": "မြန်မာ့တိုင်းရင်းဆေးပညာ\nMixed English and မြန်မာ text.",
            },
            {"page": 2, "text": "ဒုတိယ စာမျက်နှာ\nSecond page paragraph.\n\nနောက်ထပ် စာပိုဒ်။"},
        ]

        pdf_response = self.client.post(
            "/api/export/pdf", json={"filename": "sample report.pdf", "pages": pages}
        )
        self.assertEqual(pdf_response.status_code, 200, pdf_response.text)
        self.assertIn("application/pdf", pdf_response.headers["content-type"])
        disposition = pdf_response.headers["content-disposition"]
        self.assertIn("attachment", disposition)
        self.assertIn("sample%20report_edited.pdf", disposition)
        self.assertTrue(pdf_response.content.startswith(b"%PDF-"))

        pdf = pymupdf.open("pdf", pdf_response.content)
        try:
            self.assertGreaterEqual(pdf.page_count, 2)
            first_text = pdf[0].get_text().replace("\u200b", "")
            second_text = pdf[1].get_text().replace("\u200b", "")
            self.assertIn("sample report", first_text)
            self.assertIn("မြန်မာ့တိုင်းရင်းဆေးပညာ", first_text)
            self.assertIn("Mixed English and မြန်မာ text.", first_text)
            self.assertIn("Page 1 of", first_text)
            self.assertIn("ဒုတိယ စာမျက်နှာ", second_text)
            self.assertIn("Second page paragraph.", second_text)
            self.assertIn("Page 2 of", second_text)
            font_names = " ".join(
                str(font[3]) for page in pdf for font in page.get_fonts()
            )
            self.assertIn("Pyidaungsu", font_names)
        finally:
            pdf.close()

        docx_response = self.client.post(
            "/api/export/docx", json={"filename": "sample report.pdf", "pages": pages}
        )
        self.assertEqual(docx_response.status_code, 200, docx_response.text)
        self.assertIn(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            docx_response.headers["content-type"],
        )
        self.assertIn("sample%20report_edited.docx", docx_response.headers["content-disposition"])
        self.assertTrue(docx_response.content.startswith(b"PK"))

        archive = zipfile.ZipFile(io.BytesIO(docx_response.content))
        names = archive.namelist()
        self.assertIn("word/document.xml", names)
        footer_names = [name for name in names if name.startswith("word/footer")]
        self.assertTrue(footer_names)
        footer_xml = archive.read(footer_names[0]).decode("utf-8")
        self.assertIn("PAGE", footer_xml)
        self.assertIn("NUMPAGES", footer_xml)
        archive.close()

        word_doc = Document(io.BytesIO(docx_response.content))
        paragraphs = [paragraph.text for paragraph in word_doc.paragraphs]
        joined = "\n".join(paragraphs)
        self.assertIn("sample report", joined)
        self.assertIn("OCR TRANSCRIPT", joined)
        self.assertIn("Page 1", joined)
        self.assertIn("Page 2", joined)
        self.assertIn("မြန်မာ့တိုင်းရင်းဆေးပညာ", joined)
        self.assertIn("Second page paragraph.", joined)
        self.assertIn("Burmese OCR Studio", word_doc.sections[0].header.paragraphs[0].text)
        script_fonts = []
        for paragraph in word_doc.paragraphs:
            for run in paragraph.runs:
                rpr = run._element.rPr
                if rpr is not None and rpr.rFonts is not None:
                    script_fonts.append(rpr.rFonts.get(qn("w:cs")))
        self.assertIn("Myanmar Text", script_fonts)

    def test_surya_html_to_text_conversion(self) -> None:
        blocks = [
            SimpleNamespace(
                reading_order=0,
                skipped=False,
                error=False,
                html="<p>မြန်မာ့တိုင်းရင်းဆေးပညာ</p>",
            ),
            SimpleNamespace(
                reading_order=1,
                skipped=False,
                error=False,
                html=(
                    "<table><tr><th>Item</th><th>Page</th></tr>"
                    "<tr><td>ဆေး</td><td>98</td></tr></table>"
                    "<p>After table<br/>second line</p>"
                ),
            ),
            SimpleNamespace(reading_order=2, skipped=True, error=False, html="<p>skip me</p>"),
            SimpleNamespace(reading_order=3, skipped=False, error=False, html=""),
        ]
        text = application.surya_engine.page_result_to_text(
            SimpleNamespace(blocks=blocks)
        )
        self.assertIn("မြန်မာ့တိုင်းရင်းဆေးပညာ", text)
        self.assertIn("Item | Page", text)
        self.assertIn("ဆေး | 98", text)
        self.assertIn("After table\nsecond line", text)
        self.assertNotIn("skip me", text)

    def test_model_idle_unload_logic(self) -> None:
        surya = application.surya_engine
        now = 10_000.0
        idle = SimpleNamespace(running=True, busy=False, last_used=now - 301)
        busy = SimpleNamespace(running=True, busy=True, last_used=now - 301)
        fresh = SimpleNamespace(running=True, busy=False, last_used=now - 60)
        stopped = SimpleNamespace(running=False, busy=False, last_used=now - 999)
        self.assertTrue(surya._should_stop_idle(idle, now, 300))
        self.assertFalse(surya._should_stop_idle(busy, now, 300))
        self.assertFalse(surya._should_stop_idle(fresh, now, 300))
        self.assertFalse(surya._should_stop_idle(stopped, now, 300))
        self.assertFalse(surya._should_stop_idle(idle, now, 0))

        tts = application.tts_engine
        cleared: list[bool] = []
        original = (tts._ZERO_RUN, tts._ZERO_DIR, tts._LAST_USED)
        try:
            tts._ZERO_RUN = SimpleNamespace(clear_sessions=lambda: cleared.append(True))
            tts._ZERO_DIR = Path("dummy-model")
            tts._LAST_USED = time.monotonic() - 400
            self.assertTrue(tts.unload_tts_if_idle(300))
            self.assertEqual(cleared, [True])
            self.assertIsNone(tts._ZERO_RUN)

            tts._ZERO_RUN = SimpleNamespace(clear_sessions=lambda: cleared.append(True))
            tts._ZERO_DIR = Path("dummy-model")
            tts._LAST_USED = time.monotonic()
            self.assertFalse(tts.unload_tts_if_idle(300))
            self.assertIsNotNone(tts._ZERO_RUN)

            tts._LAST_USED = time.monotonic() - 999
            self.assertFalse(tts.unload_tts_if_idle(0))
            self.assertIsNotNone(tts._ZERO_RUN)
        finally:
            tts._ZERO_RUN, tts._ZERO_DIR, tts._LAST_USED = original

    def test_tts_validation_and_availability(self) -> None:
        health = self.client.get("/api/health").json()
        tts = health["tts"]
        empty = self.client.post("/api/tts", json={"text": "   \n"})
        self.assertEqual(empty.status_code, 400)
        self.assertIn("no text", empty.json()["detail"].lower())

        if not tts["ready"]:
            unavailable = self.client.post("/api/tts", json={"text": "မင်္ဂလာပါ"})
            self.assertEqual(unavailable.status_code, 503)
            self.assertIn("not ready", unavailable.json()["detail"].lower())
        else:
            spoken = self.client.post(
                "/api/tts", json={"text": "မင်္ဂလာပါ။", "voice": tts["default_voice"]}
            )
            self.assertEqual(spoken.status_code, 200, spoken.text)
            self.assertIn("audio/wav", spoken.headers["content-type"])
            self.assertTrue(spoken.content.startswith(b"RIFF"))
            bad_voice = self.client.post(
                "/api/tts", json={"text": "မင်္ဂလာပါ။", "voice": "No Such Voice"}
            )
            self.assertEqual(bad_voice.status_code, 400)
            self.assertIn("Unknown voice", bad_voice.json()["detail"])

    def test_export_validation_and_image_errors(self) -> None:
        for route in ("/api/export/pdf", "/api/export/docx"):
            empty = self.client.post(
                route, json={"filename": "empty.pdf", "pages": []}
            )
            self.assertEqual(empty.status_code, 400)
            self.assertIn("edited text", empty.json()["detail"].lower())

            whitespace = self.client.post(
                route,
                json={"filename": "empty.pdf", "pages": [{"page": 1, "text": " \n\t "}]},
            )
            self.assertEqual(whitespace.status_code, 400)

            bad_page = self.client.post(
                route,
                json={"filename": "bad.pdf", "pages": [{"page": 0, "text": "hello"}]},
            )
            self.assertEqual(bad_page.status_code, 422)

        self.assertEqual(
            self.client.get("/api/jobs/nope/pages/0/image").status_code, 404
        )


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(application.app)
        cls.client.__enter__()
        health = cls.client.get("/api/health").json()
        cls.engine_ready = any(
            item.get("id") == "tesseract" and item.get("ready")
            for item in (health.get("engines") or [])
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.__exit__(None, None, None)
        shutil.rmtree(TMP_DATA_DIR, ignore_errors=True)

    def wait_for_job(self, job_id: str, timeout: float = 60.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = self.client.get(f"/api/jobs/{job_id}")
            self.assertEqual(response.status_code, 200)
            job = response.json()
            if job["status"] not in ("queued", "processing"):
                return job
            time.sleep(0.08)
        self.fail(f"Job {job_id} did not finish within {timeout}s")

    def upload_pdf(self, **overrides: str):
        data = {
            "languages": "mya+eng",
            "psm": "6",
            "zoom": "3",
            "cleanup": "true",
            **overrides,
        }
        with UPSTREAM_PDF.open("rb") as handle:
            return self.client.post(
                "/api/jobs",
                files={"file": ("test.pdf", handle, "application/pdf")},
                data=data,
            )

    def test_health_and_static_pages(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        health = response.json()
        for key in ("ready", "tesseract", "tessdata", "defaults", "allowed", "limits", "engines", "surya", "tts"):
            self.assertIn(key, health)
        self.assertEqual(health["defaults"]["languages"], "mya+eng")
        self.assertEqual(health["defaults"]["psm"], 6)
        self.assertEqual(health["defaults"]["zoom"], 3)
        engine_ids = [item["id"] for item in health["engines"]]
        self.assertEqual(engine_ids, ["tesseract", "surya"])
        self.assertEqual(health["surya"]["id"], "surya")
        self.assertTrue(any(item["ready"] for item in health["engines"]) == health["ready"])
        self.assertIn("voices", health["tts"])
        self.assertIsInstance(health["tts"]["ready"], bool)

        index = self.client.get("/")
        self.assertEqual(index.status_code, 200)
        self.assertIn("Burmese OCR Studio", index.text)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)
        self.assertEqual(self.client.get("/static/styles.css").status_code, 200)
        self.assertEqual(self.client.get("/api/jobs/missing/job").status_code, 404)

    def test_upload_validation(self) -> None:
        not_pdf = self.client.post(
            "/api/jobs",
            files={"file": ("fake.pdf", b"this is not a pdf", "application/pdf")},
        )
        self.assertEqual(not_pdf.status_code, 400)
        self.assertIn("PDF", not_pdf.json()["detail"])

        text_file = self.client.post(
            "/api/jobs",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        self.assertEqual(text_file.status_code, 400)

        with UPSTREAM_PDF.open("rb") as handle:
            unknown_engine = self.client.post(
                "/api/jobs",
                files={"file": ("test.pdf", handle, "application/pdf")},
                data={"engine": "nope"},
            )
        self.assertEqual(unknown_engine.status_code, 400)
        self.assertIn("Unknown OCR engine", unknown_engine.json()["detail"])

        surya_ready = self.client.get("/api/health").json()["surya"]["ready"]
        if not surya_ready:
            with UPSTREAM_PDF.open("rb") as handle:
                unavailable = self.client.post(
                    "/api/jobs",
                    files={"file": ("test.pdf", handle, "application/pdf")},
                    data={"engine": "surya"},
                )
            self.assertEqual(unavailable.status_code, 503)
            self.assertIn("Surya", unavailable.json()["detail"])

        if self.engine_ready:
            with UPSTREAM_PDF.open("rb") as handle:
                bad_lang = self.client.post(
                    "/api/jobs",
                    files={"file": ("test.pdf", handle, "application/pdf")},
                    data={"languages": "zzz"},
                )
            self.assertEqual(bad_lang.status_code, 400)
            self.assertIn("zzz", bad_lang.json()["detail"])

            with UPSTREAM_PDF.open("rb") as handle:
                bad_psm = self.client.post(
                    "/api/jobs",
                    files={"file": ("test.pdf", handle, "application/pdf")},
                    data={"psm": "99"},
                )
            self.assertEqual(bad_psm.status_code, 400)

    def test_ocr_pdf_export_and_delete(self) -> None:
        if not self.engine_ready:
            self.skipTest("Tesseract with Burmese data is not installed on this machine.")
        if not UPSTREAM_PDF.is_file():
            self.skipTest("Upstream test.pdf is not available.")

        response = self.upload_pdf()
        self.assertEqual(response.status_code, 202)
        job = response.json()
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["page_count"], 1)

        finished = self.wait_for_job(job["id"])
        self.assertEqual(finished["status"], "completed", finished.get("error"))
        self.assertEqual(finished["progress"], 100.0)
        self.assertEqual(finished["pages_done"], 1)
        self.assertEqual(finished["pages"][0]["status"], "done")
        self.assertTrue(finished["pages"][0]["text"].strip())
        self.assertGreater(finished["chars"], 100)

        page_image = self.client.get(f"/api/jobs/{job['id']}/pages/0/image?dpi=100")
        self.assertEqual(page_image.status_code, 200)
        self.assertIn("image/png", page_image.headers["content-type"])
        self.assertTrue(page_image.content.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(page_image.content), 1000)
        self.assertIn("max-age=3600", page_image.headers["cache-control"])
        self.assertEqual(
            self.client.get(f"/api/jobs/{job['id']}/pages/1/image").status_code, 404
        )
        self.assertEqual(
            self.client.get(f"/api/jobs/{job['id']}/pages/0/image?dpi=500").status_code,
            422,
        )

        markdown = self.client.get(f"/api/jobs/{job['id']}/download?format=md")
        self.assertEqual(markdown.status_code, 200)
        self.assertIn("text/markdown", markdown.headers["content-type"])
        self.assertIn("# OCR Results - test.pdf", markdown.text)
        self.assertIn("## Page 1", markdown.text)
        self.assertIn("```burmese", markdown.text)
        self.assertIn("_extracted.md", markdown.headers["content-disposition"])

        plain = self.client.get(f"/api/jobs/{job['id']}/download?format=txt")
        self.assertEqual(plain.status_code, 200)
        self.assertIn("text/plain", plain.headers["content-type"])
        self.assertGreater(len(plain.text), 100)

        listing = self.client.get("/api/jobs").json()
        self.assertTrue(any(item["id"] == job["id"] for item in listing["jobs"]))

        deleted = self.client.delete(f"/api/jobs/{job['id']}")
        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["ok"])
        self.assertEqual(self.client.get(f"/api/jobs/{job['id']}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/jobs/{job['id']}/download").status_code, 404)

    def test_cancel_running_job(self) -> None:
        if not self.engine_ready:
            self.skipTest("Tesseract with Burmese data is not installed on this machine.")

        original_ocr_page = application.ocr_engine.ocr_page

        def slow_ocr_page(*args, **kwargs):
            time.sleep(0.35)
            return original_ocr_page(*args, **kwargs)

        application.ocr_engine.ocr_page = slow_ocr_page
        try:
            response = self.upload_pdf()
            self.assertEqual(response.status_code, 202)
            job_id = response.json()["id"]

            for _ in range(100):
                current = self.client.get(f"/api/jobs/{job_id}").json()
                if current["status"] in ("processing", "completed"):
                    break
                time.sleep(0.02)

            cancel = self.client.post(f"/api/jobs/{job_id}/cancel")
            self.assertEqual(cancel.status_code, 200)
            self.assertIn(cancel.json()["status"], ("processing", "cancelled"))

            finished = self.wait_for_job(job_id)
            self.assertEqual(finished["status"], "cancelled")
            self.assertFalse(finished["cancel_requested"])
            second_cancel = self.client.post(f"/api/jobs/{job_id}/cancel")
            self.assertEqual(second_cancel.status_code, 409)
            self.assertEqual(self.client.delete(f"/api/jobs/{job_id}").status_code, 200)
        finally:
            application.ocr_engine.ocr_page = original_ocr_page


if __name__ == "__main__":
    unittest.main()
