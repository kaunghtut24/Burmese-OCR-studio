# Burmese OCR Studio

A local web GUI for [yethihahtwe/BurmeseOCR](https://github.com/yethihahtwe/BurmeseOCR).
Drop in scanned PDFs, watch pages get read one by one by Tesseract or the optional
layout-aware Surya Burmese GGUF engine, review each page next to its original scan, fix or
AI-refine the text, and export Markdown, plain text, a formatted PDF or an editable Word
document.

Everything runs on your computer. There is no login, no cloud service and no CDN.

## What it does

- **Burmese + English OCR** using the same pipeline as the upstream `script.py`:
  PDF page → rendered image → Tesseract with `--oem 3 --psm 6 -l mya+eng` (configurable).
- **Alternative engine (optional) — Surya Burmese (GGUF)**: a local vision-language OCR
  model served by llama.cpp that reads full pages with layout and tables. It handles
  modern Burmese and Pali (in Burmese script) and is selectable per job in **OCR options**.
  See [OCR engines](#ocr-engines).
- **Batch queue**: add several PDFs at once; they are processed one at a time in a single
  background worker so the UI stays responsive.
- **Live progress**: page-by-page progress, page tabs, and text that appears as each page
  finishes.
- **Side-by-side review**: every finished page shows the original PDF page image next to
  an editable text box. Click the image to open the full-size scan in a new tab.
- **AI refinement (optional)**: connect any OpenAI-compatible `/chat/completions` provider
  (cloud or local) to fix Burmese/English OCR mistakes in editable text. Review the result
  side by side, undo an AI change, or edit manually. The PDF and page images are never sent.
- **Formatted exports**: download `.md` or `.txt` from the browser, or generate a formatted
  A4 `.pdf` (embedded Pyidaungsu Myanmar font with HarfBuzz shaping, page headings and
  header/footer) and an editable Word `.docx` from the server. Exports include your current
  page edits and AI refinements.
- **Read aloud (TTS, optional)**: hear the active page's text — including your edits and AI
  refinements — using the offline Zero ONNX Burmese/English model with four selectable
  voices.
- **Cancel / delete**: stop a running job after the current page, or remove finished jobs
  and their files from local history.
- **Setup guide built in**: checks Tesseract, the optional Surya engine, their language
  data and Python packages, and shows platform-specific install commands.
- **Responsive UI**: collapsible upload/queue sidebar (your preference is remembered),
  two-column workspace on desktop and a stacked layout on narrow screens.

## Requirements

- **Python 3.11+**
- **Tesseract OCR 5** (`tesseract` on `PATH`), with the `mya` (Burmese) and `eng` (English)
  language files installed.
- Python packages listed in [`requirements.txt`](requirements.txt): FastAPI, Uvicorn,
  PyMuPDF, pytesseract, Pillow, httpx, python-docx, fpdf2 and uharfbuzz.
- The bundled Myanmar fonts in [`fonts/`](fonts/) (Pyidaungsu Regular/Bold primary, Noto
  Sans Myanmar fallback — both SIL OFL licensed) for formatted PDF export.
- Optional Surya engine: the `surya-ocr` Python package,
  `beautifulsoup4`, the two GGUF files from
  [`pndaza/surya-ocr-burmese-8bit-GGUF`](https://huggingface.co/pndaza/surya-ocr-burmese-8bit-GGUF)
  and a local `llama-server` binary (llama.cpp, or LM Studio's bundled backend). See
  [OCR engines](#ocr-engines).
- Optional TTS: Python packages in [`requirements-tts.txt`](requirements-tts.txt)
  (`onnxruntime`, `misaki`, `phonemizer-fork`, `espeakng-loader`) and the Zero ONNX model
  from [`amkyawdev/zero-onnx-myanmar`](https://huggingface.co/amkyawdev/zero-onnx-myanmar)
  (~726 MB for all four voices). See [Read aloud (TTS)](#read-aloud-tts).

> The app can also find Tesseract if it is installed with Scoop (`scoop install tesseract
> tesseract-languages`) or in a standard system location. If Tesseract lives somewhere
> unusual, set `TESSERACT_CMD` (see [Configuration](#configuration)).

## Quick start

### Windows

```bat
cd burmese-ocr-web
setup.bat
start.bat
```

`setup.bat` creates `.venv`, installs the Python packages and tells you if anything needs
attention. `start.bat` launches the server and opens <http://127.0.0.1:8000/> in your
browser.

If Tesseract is not installed yet, the app still starts; use the **Setup guide** button in
the top bar. The recommended Windows command is:

```powershell
scoop install tesseract tesseract-languages
```

### macOS / Linux

```bash
cd burmese-ocr-web
chmod +x setup.sh start.sh
./setup.sh
./start.sh
```

Install Tesseract first:

```bash
# Ubuntu / Debian
sudo apt install tesseract-ocr tesseract-ocr-mya tesseract-ocr-eng

# macOS (Homebrew)
brew install tesseract tesseract-lang
```

### Manual start (any platform)

```bash
cd burmese-ocr-web
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py --open
```

Then open <http://127.0.0.1:8000/>. `python app.py --help` lists the CLI flags.

## Using the app

1. **Add a document** — drop PDFs on the drop zone or click it to browse. Multiple PDFs
   are queued in order. Only PDF files are accepted (up to 100 MB each by default).
2. **Choose options** (optional) - expand **OCR options** before adding files. Pick the
   OCR engine, then choose any engine-specific options. Tesseract defaults match the
   upstream script; Surya uses the render quality and handles languages/layout itself.
3. **Watch progress** — the queue and the result panel update live. You can keep adding
   files while another job is running. Use the **Hide sidebar / Show sidebar** button in
   the top bar to give the review workspace more room (remembered in local storage).
4. **Review & edit** — the review panel shows one page at a time with the original scan
   beside its editable text box. Use **Previous / Next** (or the ← / → keys) to move
   between pages. The scan pane has **− / + / Fit** zoom controls; zoomed scans scroll inside
   the pane, and clicking the image still opens it full size in a new tab. The scan and text
   panes are equal width and height for side-by-side comparison.
5. **Read aloud** (optional) — pick a voice in the toolbar and click **Read page** to hear
   the current page's text (including your edits). Click **Cancel** while speech is being
   prepared, or **Stop** while it is playing. Changing pages stops playback automatically.
6. **Refine with AI** (optional) — click **Refine with AI** for all finished pages or
   **Refine** on one page. Review the changes side by side. **Undo AI** restores the text a
   page had before its AI run; typing a manual edit after a run replaces that baseline.
7. **Export** — use the export bar for **Copy text**, **Preview .md**, **TXT**,
   **Markdown**, **Formatted PDF** or **Word .docx**. Every export uses what is currently
   in the text boxes (including AI refinements) and skips empty finished pages for PDF/DOCX.

### AI refinement

Open **AI settings** (or click **Refine with AI** before configuring anything). Enter:

| Setting | Notes |
| --- | --- |
| Provider base URL | Full `http://` or `https://` address. A host with no path gets `/v1` appended; a trailing `/chat/completions` is removed. Works with OpenAI, OpenRouter, Groq, Together, Mistral, Ollama (`http://localhost:11434/v1`), LM Studio (`http://localhost:1234/v1`) and similar APIs. |
| API key | Stored locally in `data/ai_settings.json` and never returned by the API (the UI only shows the last four characters). Leave blank for local servers that don't need one. The saved key is cleared automatically when you switch to a different provider host without entering a new key. |
| Model | Model ID used for refinement, e.g. `gpt-4o-mini`, `llama3.1:8b`. **Test connection** calls `/models` and offers the provider's list as suggestions. |
| Temperature | `0`–`2` (default `0.1`). Lower is more literal. |
| Timeout | `10`–`600` seconds per page request (default `120`). |
| Reasoning effort | `Off` (default for local/private hosts), `Automatic`, `Low`, `Medium` or `High`. LM Studio/Ollama reasoning models (Gemma, Qwen, DeepSeek, GPT-OSS and similar) have hidden reasoning enabled by default and can spend the whole timeout thinking before writing anything. `Off` (sent as `reasoning_effort: "none"`) keeps proofreading fast; existing settings for local hosts default to `Off` automatically. `Automatic` omits the field. If a cloud provider rejects the field, the app retries without it. |
| Default refinement instruction | Pre-filled in the refine dialog and editable for each run. The built-in prompt asks the model to fix Burmese Unicode/diacritics and English OCR errors while preserving meaning and layout. |

When **Refine with AI** runs, each finished page is sent as text only (up to 80,000
characters per page) to the configured provider. The PDF, page images and fonts never
leave the computer. You can stop a run between or during pages; pages already refined are
kept. Test your provider first if you are unsure of its URL or key.

### OCR engines

| Engine | Best for | Notes |
| --- | --- | --- |
| **Tesseract 5** (default) | Fast local OCR with language/layout control | Whole-page OCR with `mya` + `eng`; options below apply. Requires Tesseract and its language data. |
| **Surya Burmese (GGUF)** (optional) | Dense Burmese/Pali pages, tables, multi-column layouts | Full-page VLM OCR through a local `llama-server` (llama.cpp). Output is layout-aware text with table cells separated by ` \| `. Tesseract-only language/layout/cleanup options are ignored. |

#### Setting up Surya (optional)

1. Install the Python client and HTML parser:

   ```bash
   python -m pip install -r requirements-surya.txt
   # or: python -m pip install surya-ocr beautifulsoup4
   ```

2. Download the model files (about 880 MB) into `data/models/surya-ocr-burmese/`:

   ```bash
   hf download pndaza/surya-ocr-burmese-8bit-GGUF --local-dir data/models/surya-ocr-burmese
   ```

   The expected filenames are `surya-ocr-burmese-Q8_0.gguf` and
   `surya-ocr-burmese-mmproj-F16.gguf`. Keep `data/` out of version control (it is already
   git-ignored).

3. Install `llama.cpp` (`llama-server` on `PATH`), or use an existing LM Studio
   installation. The app auto-detects LM Studio's bundled `llama-server.exe` under
   `~/.lmstudio/extensions/backends/llama.cpp-*`. Set
   `BURMESE_OCR_SURYA_LLAMA_SERVER` to override the binary path.

The app starts its own loopback-only `llama-server` on a free port when the first Surya
page runs, keeps it warm while Surya is in use, and stops it on shutdown. To save VRAM,
an idle server is also stopped automatically after **5 minutes** without Surya activity
(`BURMESE_OCR_SURYA_IDLE_TIMEOUT`, default `300` seconds; set `0` to disable). The next
Surya OCR request transparently starts it again and reloads the model. Its log is written
to `data/logs/surya_llama_server.log`. On an RTX 4070 the bundled `test.pdf` page finished
in roughly 3–5 seconds after startup.

Model details: [pndaza/surya-ocr-burmese-8bit-GGUF](https://huggingface.co/pndaza/surya-ocr-burmese-8bit-GGUF)
(fine-tune of Datalab's `surya-ocr-2`; the model card reports ~0.2–0.5% CER on an unseen
Burmese book). The Surya code is Apache 2.0; the fine-tuned weights inherit the OpenRAIL-M
(modified) license — free for research, personal use, and small startups, with broader
commercial use requiring a Datalab license. Model files are stored only on your computer.

> **Kraken model note:** [`pndaza/burmese-kraken-ocr`](https://huggingface.co/pndaza/burmese-kraken-ocr)
> was also evaluated. It is a line-recognition model only (no layout/page OCR) and its
> default baseline segmenter fragmented the dense table-of-contents test page into noisy
> single-token lines, so it is not integrated as a page engine here. Surya provides
> better full-page results without the extra segmentation step.

### OCR options

| Option | Default | Notes |
| --- | --- | --- |
| OCR engine | Tesseract 5 | Switch to Surya Burmese (GGUF) when available. Unavailable engines are disabled and list what is missing. |
| Languages (Tesseract) | Burmese + English (`mya+eng`) | `mya`, `eng`, or both. Only languages installed in `tessdata` are enabled. |
| Render quality | Balanced, `3×` (216 DPI) | `2×` (144 DPI) is faster; `4×` (288 DPI) helps with small print. Applies to both engines. |
| Page layout (`--psm`, Tesseract) | `6` — single block of text | `3` automatic, `4` single column, `11` sparse text. |
| Upstream text cleanup (Tesseract) | On | Applies the upstream replacements (`\|` → `I`, `၀` → `0`, `သ်` → `ာ`) and collapses extra blank lines. Not used by Surya. |

### Read aloud (TTS)

The optional local TTS engine uses
[`amkyawdev/zero-onnx-myanmar`](https://huggingface.co/amkyawdev/zero-onnx-myanmar)
(Apache-2.0, based on Nara Mini v1). It speaks Burmese and English offline on CPU and includes
four voices: **Shoon**, **Thazin**, **Ko Banyar** and **Htet Myat** (24 kHz mono WAV).

1. Install the TTS Python packages:

   ```bash
   python -m pip install -r requirements-tts.txt
   ```

2. Download the model into `data/models/zero-onnx-myanmar/`:

   ```bash
   hf download amkyawdev/zero-onnx-myanmar --local-dir data/models/zero-onnx-myanmar
   ```

The app auto-detects each voice folder (`encoder.onnx`, `decoder.onnx`, `voice.json`) plus
`manifest.json` and `frontend/`. When the model is ready, a **Voice** picker and **Read page**
button appear in the review toolbar. Speech is synthesized from the current editable text
(including corrections and AI refinements), played in the browser and never sent to any
provider. Cached ONNX sessions are automatically unloaded after **5 minutes** without TTS
use (`BURMESE_OCR_TTS_IDLE_TIMEOUT`, default `300` seconds; set `0` to disable) and reload
on the next **Read page** request. Set `BURMESE_OCR_TTS_MODEL_DIR` to use a different model
folder. English and mixed-language text needs the eSpeak G2P dependencies from
`requirements-tts.txt`; Burmese-only text works with the core ONNX runtime packages.

### Queue actions

- **Cancel OCR** — asks the worker to stop after the page it is currently reading. Pages
  already finished stay available for export; pages not started are marked skipped.
- **Remove from history** (trash icon) — deletes the job's uploaded PDF, result text and
  result files from `burmese-ocr-web/data/`. Running jobs must be cancelled first.

## How it works

The upstream project is a Python script that converts a PDF with PyMuPDF, renders each
page, runs `pytesseract` with Tesseract, applies cleanup replacements and writes a
Markdown file. This project keeps that pipeline (`ocr_engine.py` + the worker in
`app.py`) and adds:

- a FastAPI server with a small JSON API;
- a single sequential background worker with job persistence under `data/`;
- a no-build static frontend (`static/index.html`, `styles.css`, `app.js`);
- on-demand original page images (`GET /api/jobs/{id}/pages/{n}/image`) for side-by-side review;
- an optional OpenAI-compatible AI refinement layer (`ai_client.py`, settings in
  `data/ai_settings.json`);
- an optional Surya Burmese GGUF engine (`surya_engine.py`) that manages a private
  `llama-server` process, renders pages and converts Surya's layout/table HTML to plain
  editable text;
- an optional offline TTS layer (`tts_engine.py` + `POST /api/tts`) using Zero ONNX to
  synthesize the active page's current text as WAV audio for browser playback;
- server-side formatted exports (`exporters.py`): A4 PDF via fpdf2 + HarfBuzz with embedded
  Pyidaungsu/Noto Sans Myanmar fonts, and editable DOCX via python-docx;
- client-side editing, Markdown preview, Markdown/TXT downloads, clipboard copy, modals and
  toasts (no build step, no CDN).

The original upstream repository is kept alongside this project in local development at
`../burmese-ocr-upstream/` for reference. A copy of its `test.pdf` is included at
`tests/fixtures/test.pdf` so the test suite runs from a fresh clone.

## Configuration

Environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `BURMESE_OCR_DATA_DIR` | `burmese-ocr-web/data` | Where uploaded PDFs, job JSON and results are stored. |
| `BURMESE_OCR_MAX_UPLOAD_MB` | `100` | Maximum PDF size per upload (1–1024 MB). |
| `BURMESE_OCR_PAGE_TIMEOUT` | `300` | Seconds allowed for OCR of one page (10–3600). |
| `TESSERACT_CMD` | auto-detected | Full path to the `tesseract` executable. |
| `TESSDATA_PREFIX` | auto-detected | Folder containing `*.traineddata` files. |
| `BURMESE_OCR_SURYA_MODEL_PATH` | `data/models/surya-ocr-burmese/surya-ocr-burmese-Q8_0.gguf` | Override the Surya GGUF model path. |
| `BURMESE_OCR_SURYA_MMPROJ_PATH` | `data/models/surya-ocr-burmese/surya-ocr-burmese-mmproj-F16.gguf` | Override the Surya vision projector path. |
| `BURMESE_OCR_SURYA_LLAMA_SERVER` | auto-detected | Full path to `llama-server` (also accepts `LLAMA_CPP_BINARY`). LM Studio's bundled backend is auto-detected. |
| `BURMESE_OCR_SURYA_CTX_SIZE` | `12288` | llama.cpp context size for the Surya server. |
| `BURMESE_OCR_SURYA_NGL` | `99` | GPU layers passed to llama.cpp; set `0` for CPU-only. |
| `BURMESE_OCR_SURYA_EXTRA_ARGS` | _(empty)_ | Extra arguments appended to the private `llama-server` command. |
| `BURMESE_OCR_SURYA_IDLE_TIMEOUT` | `300` | Seconds of Surya inactivity before `llama-server` is unloaded (frees VRAM); `0` disables. |
| `BURMESE_OCR_TTS_MODEL_DIR` | `data/models/zero-onnx-myanmar` | Override the Zero ONNX TTS model folder. |
| `BURMESE_OCR_TTS_IDLE_TIMEOUT` | `300` | Seconds of TTS inactivity before ONNX sessions are unloaded (frees RAM); `0` disables. |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Bind address and port (CLI `--host` / `--port` override). |
| `BURMESE_OCR_AI_BASE_URL` | _(empty)_ | Default OpenAI-compatible base URL when no `ai_settings.json` value exists. |
| `BURMESE_OCR_AI_API_KEY` | _(empty)_ | Default provider key (prefer the AI settings dialog so it stays out of your environment). |
| `BURMESE_OCR_AI_MODEL` | _(empty)_ | Default model ID. |
| `BURMESE_OCR_AI_TEMPERATURE` | `0.1` | Default sampling temperature (0–2). |
| `BURMESE_OCR_AI_TIMEOUT` | `120` | Default per-page request timeout in seconds (10–600). |
| `BURMESE_OCR_AI_REASONING_EFFORT` | `auto` | `none`, `low`, `medium`, `high` or `auto`. Local/private hosts default to `none` when unset. |
| `BURMESE_OCR_AI_INSTRUCTION` | built-in prompt | Default refinement instruction. |

The server binds to `127.0.0.1` by default, so only this computer can reach it. Values
saved from the **AI settings** dialog take precedence over the `BURMESE_OCR_AI_*`
environment defaults.

## Data and privacy

- OCR runs locally and files never leave your machine unless you explicitly use **Refine
  with AI** with a cloud provider.
- Uploaded PDFs, job state and result files live in `burmese-ocr-web/data/` (ignored by
  git). Delete a job in the queue to remove its files; you can also delete the whole
  `data/` folder when the app is stopped. Downloaded Surya model files live under
  `data/models/surya-ocr-burmese/` and the private llama-server log under `data/logs/`.
- Surya inference starts a `llama-server` bound to `127.0.0.1` on a random free port; it
  only serves the local app, is stopped with the app, and is unloaded after 5 minutes idle
  so GPU memory is not held indefinitely. The next Surya page starts it again automatically.
- TTS runs locally on CPU via ONNX Runtime. The Zero ONNX model lives under
  `data/models/zero-onnx-myanmar/` and synthesized speech stays in browser memory (temporary
  blob URL) until playback ends or is stopped. ONNX sessions are unloaded after 5 minutes
  idle and reloaded on the next read-aloud request.
- AI settings (including the API key) are stored in `data/ai_settings.json`. The public
  settings API only reports whether a key is saved and its last four characters, never the
  key itself. If you switch the base URL to a different host and save without a new key,
  the old key is cleared rather than sent to the new provider.
- A refinement request sends only the text of the selected page(s) and your instruction to
  the configured provider; PDFs, page images and setup data stay local.
- Edits and AI refinements made in the text boxes are kept in browser memory only.
  Download or copy before reloading if you want to keep them. Page images are fetched from
  the local server and cached briefly by the browser.
- Jobs are processed sequentially; a second PDF waits until the current one finishes.

## API

Useful for scripting or debugging (interactive docs at `/api/docs`):

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Engine status: Tesseract/tessdata, Surya availability/model/llama-server, TTS availability/voices, `engines` list, defaults and issues. |
| `GET` | `/api/jobs` | Queue summaries: `{ "jobs": [...], "active": n }` (optional `?limit=1..200`, default 50). |
| `POST` | `/api/jobs` | Upload a PDF (`multipart/form-data`): `file`, optional `engine` (`tesseract` or `surya`), `languages`, `psm`, `zoom`, `cleanup`. Returns `202` with the job. Tesseract options are ignored for Surya. |
| `GET` | `/api/jobs/{id}` | Full job including per-page text, status and errors. |
| `GET` | `/api/jobs/{id}/pages/{n}/image?dpi=72..150` | PNG of original PDF page `n` (0-based; default 110 DPI) for review. |
| `POST` | `/api/jobs/{id}/cancel` | Request cancellation of a queued or running job. |
| `DELETE` | `/api/jobs/{id}` | Delete a finished/cancelled/failed job and its files. |
| `GET` | `/api/jobs/{id}/download?format=md\|txt` | Download server-stored result built from OCR output (not browser edits). |
| `GET` | `/api/ai/settings` | Public AI settings (configured flag, URL, model, masked key presence). |
| `PUT` | `/api/ai/settings` | Save AI provider settings; rejects half-configured URLs/models and out-of-range values. |
| `POST` | `/api/ai/test` | Test the draft or saved provider by calling `/models` (20 s timeout). |
| `POST` | `/api/ai/refine` | Refine one block of text: `{ "text": "...", "instruction": "..." }`. Returns cleaned text, model and timing; never returns the API key. |
| `POST` | `/api/tts` | Synthesize speech locally: `{ "text": "...", "voice": "Shoon" }`. Returns 24 kHz mono WAV (`audio/wav`). |
| `POST` | `/api/export/pdf` | Build a formatted A4 PDF: `{ "filename": "doc.pdf", "pages": [{ "page": 1, "text": "..." }] }`. |
| `POST` | `/api/export/docx` | Build an editable Word document with the same JSON body. |

Job statuses: `queued`, `processing`, `completed`, `failed`, `cancelled`.
Page statuses: `pending`, `processing`, `done`, `error`, `skipped`.
Export endpoints return `400` when there is no non-blank text and `422` for invalid page
numbers/shapes.

## Tests

```bash
cd burmese-ocr-web
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The tests use FastAPI's `TestClient`, a temporary data directory, the bundled fixture
`tests/fixtures/test.pdf` (from the upstream repository) and a local fake
OpenAI-compatible HTTP server (`http.server`) to exercise AI test/refine/error paths
without contacting any external provider. OCR, cancellation, page-image and export tests
skip automatically when Tesseract with Burmese/English data is not installed; export
validation tests run without it. The
Surya HTML-to-text conversion is covered by a unit test; a full Surya OCR run additionally
needs the optional model files and `llama-server`.

## Project layout

```text
burmese-ocr-web/
├─ app.py               FastAPI app, job manager, worker, API routes
├─ ai_client.py         OpenAI-compatible AI settings store, connection test, refine
├─ exporters.py         Formatted PDF (fpdf2 + HarfBuzz) and DOCX (python-docx) builders
├─ ocr_engine.py        Tesseract/tessdata detection, OCR helpers, cleanup
├─ surya_engine.py      Surya GGUF model discovery, llama-server manager, OCR/HTML text
├─ tts_engine.py        Zero ONNX TTS wrapper, voice discovery, WAV synthesis
├─ fonts/               Pyidaungsu + Noto Sans Myanmar Regular/Bold + OFL licenses
├─ static/
│  ├─ index.html        App shell, sidebar toggle, AI/settings/refine/confirm modals
│  ├─ styles.css        Responsive editorial UI, side-by-side review, AI controls
│  ├─ app.js            Queue, polling, editing, AI refinement, exports, modals, toasts
│  └─ favicon.svg
├─ tests/test_app.py    API tests (OCR, queue, AI, page images, PDF/DOCX exports)
├─ requirements.txt     Runtime dependencies
├─ requirements-surya.txt  Optional Surya engine dependencies
├─ requirements-tts.txt    Optional Zero ONNX TTS dependencies
├─ requirements-dev.txt Test dependencies
├─ setup.bat / start.bat        Windows helpers
├─ setup.sh / start.sh          macOS/Linux helpers
└─ data/                Local jobs/results/AI settings (created on first run, git-ignored)
```

## Troubleshooting

- **“OCR engine needs setup”** — open the Setup guide. Check that `tesseract --version`
  works and `tesseract --list-langs` includes `mya` and `eng`. Click **Recheck engine**
  after installing; a restart is usually only needed if you changed `TESSERACT_CMD` or
  `PATH` for the server process.
- **Burmese text missing / empty results** — `mya.traineddata` is missing, or the PDF
  pages are blank/low quality. Try `4×` render quality. The upstream `tesseract-languages`
  package installs all 125 `tessdata_fast` languages.
- **Port already in use** — start with `python app.py --port 8010` (or set `PORT`).
- **Large PDFs** — pages are processed one at a time and each has a 300 s timeout. Raise
  `BURMESE_OCR_MAX_UPLOAD_MB` for files over 100 MB and `BURMESE_OCR_PAGE_TIMEOUT` for
  very dense pages.
- **Copy button says it failed** — some embedded browsers block clipboard access. The
  text is still selected/available; use the download buttons instead.
- **AI refinement fails** — open **AI settings** and click **Test connection**. Check that
  the base URL ends in `/v1` for most providers (`https://api.openai.com/v1`), that the
  model ID matches one listed by `/models`, and that the API key is valid. A `404` usually
  means the base URL path or model name is wrong; `401/403` means the key was rejected.
  Local servers such as Ollama or LM Studio must be running, have the selected model loaded,
  and allow the app's machine to connect (LM Studio: start the local server on port `1234`
  and use `http://localhost:1234/v1`; a LAN/link-local address such as
  `http://192.168.x.x:1234/v1` also works when the server is listening on all interfaces).
  A `504` or a message about hidden reasoning means the model thought for too long: set
  **Reasoning effort** to **Off**, then retry. If the provider is slow, raise the timeout in
  AI settings.
- **Surya option is disabled / "setup needed"** — run **Setup guide** or open
  `/api/health` and read `surya.issues`. It needs `surya-ocr` + `beautifulsoup4`, both GGUF
  files in `data/models/surya-ocr-burmese/`, and a `llama-server` binary. If LM Studio is
  installed the app auto-detects its backend; otherwise install llama.cpp or set
  `BURMESE_OCR_SURYA_LLAMA_SERVER`. Check `data/logs/surya_llama_server.log` if startup
  fails (old GGUF/llama.cpp versions may not support the Surya architecture).
- **Surya page fails or is very slow** — try `3×` render quality, close other GPU-heavy
  apps, or lower `BURMESE_OCR_SURYA_CTX_SIZE` if memory is tight. The first job after an
  idle unload pays the model load/startup cost again. Use the Tesseract engine for
  simpler/faster text. `/api/health` → `surya.server_running` shows whether the server is
  currently loaded; it becomes `false` after the idle timeout.
- **Read page button is missing or TTS fails** — check `/api/health` under `tts` for
  `issues`/`warnings`. Install `requirements-tts.txt` and download the Zero ONNX model into
  `data/models/zero-onnx-myanmar/` (or set `BURMESE_OCR_TTS_MODEL_DIR`). English and
  mixed-language text needs `misaki`, `phonemizer-fork` and `espeakng-loader`; Burmese-only
  synthesis needs only ONNX Runtime. If the browser blocks audio after a long synthesis,
  click **Read page** again (the click is the playback permission).
- **PDF export fails or looks wrong** — PDF export embeds the bundled
  `fonts/Pyidaungsu-Regular.ttf` / `fonts/Pyidaungsu-Bold.ttf` using HarfBuzz shaping
  (`fpdf2` + `uharfbuzz`; install with `python -m pip install -r requirements.txt`).
  `fonts/NotoSansMyanmar-*.ttf` remains as a fallback if Pyidaungsu is missing. Very long
  pages automatically continue onto additional PDF pages; each OCR page starts a new PDF
  page.
- **DOCX opens without Burmese formatting** — the Word file requests *Myanmar Text* for
  complex-script runs and embeds standard page-number fields. On Windows this font is
  built in; on other systems install a Myanmar Unicode font or let Word substitute one
  (Noto Sans Myanmar or Pyidaungsu work well). The text remains fully editable either way.

## Credits and license

Pipeline and original script: [yethihahtwe/BurmeseOCR](https://github.com/yethihahtwe/BurmeseOCR)
(MIT). Alternative OCR model: [pndaza/surya-ocr-burmese-8bit-GGUF](https://huggingface.co/pndaza/surya-ocr-burmese-8bit-GGUF)
(fine-tune of [datalab-to/surya-ocr-2](https://huggingface.co/datalab-to/surya-ocr-2);
Surya code Apache 2.0, weights OpenRAIL-M modified). Offline TTS model:
[amkyawdev/zero-onnx-myanmar](https://huggingface.co/amkyawdev/zero-onnx-myanmar)
(Apache-2.0; speech model Nara Mini v1 by YeeNyunn, also Apache-2.0). This web wrapper is a
separate local interface; see `../burmese-ocr-upstream/LICENSE` for the upstream license.
