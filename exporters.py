"""Formatted document exports (PDF and Word .docx) for edited OCR text."""

from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import pymupdf
from docx import Document
from fpdf import FPDF
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

BASE_DIR = Path(__file__).resolve().parent
FONTS_DIR = BASE_DIR / "fonts"
PDF_FONT_REGULAR = FONTS_DIR / "NotoSansMyanmar-Regular.ttf"
PDF_FONT_BOLD = FONTS_DIR / "NotoSansMyanmar-Bold.ttf"

PAGE_WIDTH_PT = 595.0  # A4
PAGE_HEIGHT_PT = 842.0
MARGIN_X = 56.0
CONTENT_TOP = 66.0
CONTENT_BOTTOM = 782.0

INK = "1F1A16"
INK_SOFT = "4C433C"
MUTED = "766B62"
JADE = "0D6B5D"
JADE_DARK = "084D43"
LINE = "D3C5B3"

DOCX_LATIN_FONT = "Calibri"
DOCX_MYANMAR_FONT = "Myanmar Text"


class ExportError(Exception):
    """User-facing export error."""


def _normalize_pages(pages: Iterable[dict[str, Any]]) -> list[tuple[int, str]]:
    cleaned: list[tuple[int, str]] = []
    for item in pages:
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("page"))
        except (TypeError, ValueError):
            continue
        text = str(item.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
        text = text.strip("\n")
        if not text.strip():
            continue
        cleaned.append((max(1, number), text))
    if not cleaned:
        raise ExportError("Add some edited text before exporting.")
    return cleaned


def _display_title(filename: str) -> str:
    name = Path(str(filename or "document.pdf")).name.strip() or "document.pdf"
    stem = re.sub(r"\.pdf$", "", name, flags=re.I).strip()
    return stem or "document"


# ------------------------------------------------------------------------ PDF
PDF_FONT_PRIMARY_REGULAR = FONTS_DIR / "Pyidaungsu-Regular.ttf"
PDF_FONT_PRIMARY_BOLD = FONTS_DIR / "Pyidaungsu-Bold.ttf"
PDF_FONT_FALLBACK_REGULAR = FONTS_DIR / "NotoSansMyanmar-Regular.ttf"
PDF_FONT_FALLBACK_BOLD = FONTS_DIR / "NotoSansMyanmar-Bold.ttf"
PDF_BODY_FONT = "OCR-Regular"
PDF_BOLD_FONT = "OCR-Bold"
PDF_BODY_SIZE = 10.5
PDF_BODY_LINE_HEIGHT = 18.06
PDF_PAGE_BREAK_MARGIN = PAGE_HEIGHT_PT - CONTENT_BOTTOM
PDF_ZERO_WIDTH = "\u200b"


def _rgb(color: str) -> tuple[int, int, int]:
    value = color.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _pdf_font_paths() -> tuple[Path, Path]:
    """Prefer the standard Pyidaungsu font, falling back to bundled Noto Sans Myanmar."""
    if PDF_FONT_PRIMARY_REGULAR.is_file() and PDF_FONT_PRIMARY_BOLD.is_file():
        return PDF_FONT_PRIMARY_REGULAR, PDF_FONT_PRIMARY_BOLD
    if PDF_FONT_FALLBACK_REGULAR.is_file() and PDF_FONT_FALLBACK_BOLD.is_file():
        return PDF_FONT_FALLBACK_REGULAR, PDF_FONT_FALLBACK_BOLD
    raise ExportError(
        "Myanmar PDF fonts are missing from the fonts/ folder. "
        "Restore Pyidaungsu-Regular.ttf, Pyidaungsu-Bold.ttf (or the bundled Noto "
        "Sans Myanmar fonts) before exporting."
    )


class _OCRPDF(FPDF):
    """A4 PDF with repeating header/footer and HarfBuzz-shaped Myanmar text."""

    def __init__(self, regular_font: Path, bold_font: Path) -> None:
        super().__init__(format="A4", unit="pt")
        self.set_margins(MARGIN_X, CONTENT_TOP, MARGIN_X)
        self.set_auto_page_break(True, margin=PDF_PAGE_BREAK_MARGIN)
        self.alias_nb_pages()
        self.add_font(PDF_BODY_FONT, "", str(regular_font))
        self.add_font(PDF_BOLD_FONT, "B", str(bold_font))
        self.set_text_shaping(True, script="Mymr", language="my")

    def header(self) -> None:
        self.set_font("helvetica", "", 7.5)
        self.set_text_color(*_rgb(INK_SOFT))
        self.set_xy(MARGIN_X, 30)
        self.cell(0, 10, "Burmese OCR Studio", align="L")
        self.set_draw_color(*_rgb(LINE))
        self.set_line_width(0.6)
        self.line(MARGIN_X, 46, PAGE_WIDTH_PT - MARGIN_X, 46)

    def footer(self) -> None:
        self.set_auto_page_break(False)
        try:
            self.set_draw_color(*_rgb(LINE))
            self.set_line_width(0.6)
            self.line(
                MARGIN_X,
                CONTENT_BOTTOM + 14,
                PAGE_WIDTH_PT - MARGIN_X,
                CONTENT_BOTTOM + 14,
            )
            self.set_font("helvetica", "", 7.5)
            self.set_text_color(*_rgb(INK_SOFT))
            self.set_xy(MARGIN_X, CONTENT_BOTTOM + 18)
            self.cell(0, 10, "OCR transcript - edited text", align="L")
            self.set_xy(MARGIN_X, CONTENT_BOTTOM + 18)
            self.cell(0, 10, f"Page {self.page_no()} of {{nb}}", align="R")
        finally:
            self.set_auto_page_break(True, margin=PDF_PAGE_BREAK_MARGIN)


def _is_combining(char: str) -> bool:
    return unicodedata.category(char).startswith("M") or char in (
        "\u200c",
        "\u200d",
        "\ufe0f",
    )


def _wrap_title_lines(pdf: _OCRPDF, title: str) -> list[str]:
    """Wrap the filename title without splitting Myanmar combining clusters."""
    lines: list[str] = []
    for raw_line in title.split("\n"):
        if not raw_line:
            lines.append("")
            continue
        clusters: list[str] = []
        for char in raw_line:
            if _is_combining(char) and clusters:
                clusters[-1] += char
            else:
                clusters.append(char)
        current = ""
        for cluster in clusters:
            candidate = current + cluster
            if current and pdf.get_string_width(candidate) > pdf.epw:
                split_at = current.rfind(" ")
                if split_at > 0 and current[:split_at].strip():
                    lines.append(current[:split_at].rstrip())
                    current = current[split_at + 1 :] + cluster
                else:
                    lines.append(current.rstrip())
                    current = cluster
            else:
                current = candidate
        lines.append(current.rstrip())
    return lines[:3] or [title]


def _draw_pdf_body(pdf: _OCRPDF, text: str) -> None:
    """Flow body text into the page; FPDF handles continuation pages."""
    pdf.set_font(PDF_BODY_FONT, "", PDF_BODY_SIZE)
    pdf.set_text_color(*_rgb(INK))
    for raw_line in text.split("\n"):
        line = raw_line.rstrip()
        if not line.strip():
            if pdf.get_y() + PDF_BODY_LINE_HEIGHT > pdf.page_break_trigger:
                pdf.add_page()
                pdf.set_xy(MARGIN_X, CONTENT_TOP)
            else:
                pdf.set_y(pdf.get_y() + PDF_BODY_LINE_HEIGHT)
            continue
        pdf.multi_cell(
            0,
            PDF_BODY_LINE_HEIGHT,
            line,
            align="L",
            new_x="LMARGIN",
            new_y="NEXT",
            wrapmode="WORD",
        )


def _patch_pdf_tounicode(data: bytes) -> bytes:
    """Map extra shaped glyphs to zero-width spaces instead of raw control codes.

    fpdf2 writes the correct visual glyphs for Myanmar clusters but leaves extra
    glyph variants without a ToUnicode entry, so PDF readers fall back to raw
    control characters when copying/searching. Mapping those codes to U+200B
    keeps the text layer clean; the zero-width characters can be stripped by
    consumers and are invisible.
    """
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        seen: set[int] = set()
        for page in doc:
            for font in page.get_fonts():
                font_xref = font[0]
                if font_xref in seen:
                    continue
                seen.add(font_xref)
                kind, value = doc.xref_get_key(font_xref, "ToUnicode")
                if kind != "xref":
                    continue
                stream_xref = int(value.split()[0])
                cmap = doc.xref_stream(stream_xref).decode("latin-1")
                mapping: dict[int, str] = {}
                for block in re.finditer(
                    r"\d+\s+beginbfchar(.*?)endbfchar", cmap, flags=re.S
                ):
                    for match in re.finditer(
                        r"<([0-9A-Fa-f]{4})>\s*<([0-9A-Fa-f]+)>", block.group(1)
                    ):
                        mapping[int(match.group(1), 16)] = match.group(2)
                if not mapping:
                    continue
                max_code = max(mapping)
                missing = [
                    code
                    for code in range(1, max_code + 1)
                    if code not in mapping and code != 0x20
                ]
                if not missing:
                    continue
                for code in missing:
                    mapping[code] = "200B"
                entries = [
                    f"<{code:04X}> <{val}>\n"
                    for code, val in sorted(mapping.items())
                ]
                blocks = []
                for start in range(0, len(entries), 100):
                    chunk = entries[start : start + 100]
                    blocks.append(
                        f"{len(chunk)} beginbfchar\n{''.join(chunk)}endbfchar\n"
                    )
                replacement = "".join(blocks)
                new_cmap, count = re.subn(
                    r"(?:\d+\s+beginbfchar\b.*?endbfchar\s*)+",
                    replacement,
                    cmap,
                    count=1,
                    flags=re.S,
                )
                if count:
                    doc.update_stream(stream_xref, new_cmap.encode("latin-1"))
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def build_pdf(filename: str, pages: Iterable[dict[str, Any]]) -> bytes:
    """Build a formatted, paginated A4 PDF with embedded Pyidaungsu/Noto Myanmar text."""
    regular_font, bold_font = _pdf_font_paths()
    cleaned = _normalize_pages(pages)
    title = _display_title(filename)
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")

    try:
        pdf = _OCRPDF(regular_font, bold_font)
    except Exception as exc:
        message = str(exc)
        if "uharfbuzz" in message.lower():
            raise ExportError(
                "PDF text shaping needs uharfbuzz. Run: "
                "python -m pip install -r requirements.txt"
            ) from exc
        raise ExportError(f"Could not initialise PDF export: {message}") from exc

    try:
        pdf.set_title(title)
        pdf.set_author("Burmese OCR Studio")
        pdf.set_subject("OCR transcript - edited text")
        pdf.set_creator("Burmese OCR Studio")
    except Exception:
        pass

    pdf.add_page()
    y = CONTENT_TOP

    pdf.set_font("helvetica", "B", 8)
    pdf.set_text_color(*_rgb(JADE))
    pdf.set_xy(MARGIN_X, y)
    pdf.cell(0, 10, "OCR TRANSCRIPT", align="L")
    y += 16

    pdf.set_font(PDF_BOLD_FONT, "B", 21)
    pdf.set_text_color(*_rgb(INK))
    title_line_height = 31.5
    for line in _wrap_title_lines(pdf, title):
        pdf.set_xy(MARGIN_X, y)
        pdf.cell(0, title_line_height, line, align="L")
        y += title_line_height

    pdf.set_font("helvetica", "", 8.5)
    pdf.set_text_color(*_rgb(MUTED))
    pdf.set_xy(MARGIN_X, y + 2)
    pdf.cell(
        0,
        11,
        f"{len(cleaned)} page{'s' if len(cleaned) != 1 else ''} · generated {generated}",
        align="L",
    )
    y += 18
    pdf.set_draw_color(*_rgb(LINE))
    pdf.set_line_width(0.8)
    pdf.line(MARGIN_X, y, PAGE_WIDTH_PT - MARGIN_X, y)
    y += 16

    for index, (number, text) in enumerate(cleaned):
        if index > 0:
            pdf.add_page()
            y = CONTENT_TOP

        pdf.set_font("helvetica", "B", 12.5)
        pdf.set_text_color(*_rgb(JADE_DARK))
        pdf.set_xy(MARGIN_X, y)
        pdf.cell(0, 16, f"Page {number}", align="L")
        heading_rule = y + 21
        pdf.set_draw_color(*_rgb("CFE2DD"))
        pdf.set_line_width(0.6)
        pdf.line(MARGIN_X, heading_rule, PAGE_WIDTH_PT - MARGIN_X, heading_rule)
        pdf.set_xy(MARGIN_X, heading_rule + 8)
        _draw_pdf_body(pdf, text)

    data = bytes(pdf.output())
    try:
        return _patch_pdf_tounicode(data)
    except Exception:
        return data


# ----------------------------------------------------------------------- DOCX
def _set_rfonts(rpr, latin: str, myanmar: str) -> None:
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:ascii"), latin)
    rfonts.set(qn("w:hAnsi"), latin)
    rfonts.set(qn("w:cs"), myanmar)
    rfonts.set(qn("w:eastAsia"), myanmar)


def _style_run(
    run,
    *,
    size: float | None = None,
    bold: bool | None = None,
    color: str | None = None,
    latin: str = DOCX_LATIN_FONT,
    myanmar: str = DOCX_MYANMAR_FONT,
    italic: bool | None = None,
) -> None:
    run.font.name = latin
    rpr = run._element.get_or_add_rPr()
    _set_rfonts(rpr, latin, myanmar)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def _set_character_spacing(run, points: float) -> None:
    rpr = run._element.get_or_add_rPr()
    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:val"), str(int(points * 20)))
    rpr.append(spacing)


def _paragraph_bottom_border(paragraph, color: str = LINE, size: int = 8) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    borders = ppr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        ppr.append(borders)
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), str(size))
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), color)
    borders.append(bottom)


_FIELD_COUNTER = 0


def _add_simple_field(paragraph, instruction: str, placeholder: str = "1") -> None:
    """Append a Word field (PAGE / NUMPAGES) that updates when opened."""
    global _FIELD_COUNTER
    _FIELD_COUNTER += 1
    run = paragraph.add_run()
    _style_run(run, size=8, color=MUTED)
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {instruction} "
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = placeholder
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(instr)
    run._r.append(separate)
    run._r.append(text)
    run._r.append(end)


def _add_header_footer(doc: Document) -> None:
    section = doc.sections[0]
    header = section.header
    header_para = header.paragraphs[0]
    header_para.text = ""
    header_para.paragraph_format.space_after = Pt(4)
    header_run = header_para.add_run("Burmese OCR Studio  ·  OCR transcript")
    _style_run(header_run, size=8, color=MUTED)
    _paragraph_bottom_border(header_para, color="E7DED1", size=4)

    footer = section.footer
    footer_para = footer.paragraphs[0]
    footer_para.text = ""
    footer_para.paragraph_format.tab_stops.add_tab_stop(Mm(166), WD_TAB_ALIGNMENT.RIGHT)
    left_run = footer_para.add_run("Edited text · exported from Burmese OCR Studio\tPage ")
    _style_run(left_run, size=8, color=MUTED)
    _add_simple_field(footer_para, "PAGE")
    of_run = footer_para.add_run(" of ")
    _style_run(of_run, size=8, color=MUTED)
    _add_simple_field(footer_para, "NUMPAGES")


def build_docx(filename: str, pages: Iterable[dict[str, Any]]) -> bytes:
    """Build an editable Word document with the edited OCR text."""
    cleaned = _normalize_pages(pages)
    title = _display_title(filename)
    doc = Document()
    section = doc.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.top_margin = Mm(24)
    section.bottom_margin = Mm(22)
    section.left_margin = Mm(22)
    section.right_margin = Mm(22)
    section.header_distance = Mm(10)
    section.footer_distance = Mm(10)

    normal = doc.styles["Normal"]
    normal.font.name = DOCX_LATIN_FONT
    normal.font.size = Pt(11)
    normal.font.color.rgb = RGBColor.from_string(INK)
    normal_rpr = normal.element.get_or_add_rPr()
    _set_rfonts(normal_rpr, DOCX_LATIN_FONT, DOCX_MYANMAR_FONT)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.line_spacing = 1.45

    props = doc.core_properties
    props.title = title
    props.subject = "OCR transcript - edited text"
    props.author = "Burmese OCR Studio"
    props.comments = "Edited text exported from the local Burmese OCR Studio."

    _add_header_footer(doc)

    kicker = doc.add_paragraph()
    kicker.paragraph_format.space_before = Pt(2)
    kicker.paragraph_format.space_after = Pt(4)
    kicker.paragraph_format.keep_with_next = True
    kicker_run = kicker.add_run("OCR TRANSCRIPT")
    _style_run(kicker_run, size=8, bold=True, color=JADE)
    _set_character_spacing(kicker_run, 1.2)

    title_para = doc.add_paragraph()
    title_para.paragraph_format.space_after = Pt(4)
    title_para.paragraph_format.line_spacing = 1.15
    title_para.paragraph_format.keep_with_next = True
    title_run = title_para.add_run(title)
    _style_run(title_run, size=22, bold=True, color=INK, latin="Georgia")

    subtitle = doc.add_paragraph()
    subtitle.paragraph_format.space_after = Pt(16)
    subtitle.paragraph_format.keep_with_next = True
    subtitle_text = (
        f"{len(cleaned)} page{'s' if len(cleaned) != 1 else ''} · "
        f"generated {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    )
    subtitle_run = subtitle.add_run(subtitle_text)
    _style_run(subtitle_run, size=9, color=MUTED)
    _paragraph_bottom_border(subtitle, color=LINE, size=8)

    for position, (number, text) in enumerate(cleaned):
        heading = doc.add_paragraph()
        heading.paragraph_format.space_before = Pt(10 if position == 0 else 0)
        heading.paragraph_format.space_after = Pt(8)
        heading.paragraph_format.keep_with_next = True
        heading.paragraph_format.page_break_before = position > 0
        heading_run = heading.add_run(f"Page {number}")
        _style_run(heading_run, size=13, bold=True, color=JADE_DARK)
        _paragraph_bottom_border(heading, color="CFE2DD", size=6)

        blocks = [block for block in re.split(r"\n\s*\n", text.strip()) if block.strip()]
        for block_index, block in enumerate(blocks):
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.line_spacing = 1.45
            paragraph.paragraph_format.space_after = Pt(
                8 if block_index < len(blocks) - 1 else 0
            )
            lines = [line.rstrip() for line in block.split("\n")]
            run = paragraph.add_run(lines[0])
            _style_run(run, size=11, color=INK)
            for line in lines[1:]:
                run.add_break()
                run.add_text(line)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
