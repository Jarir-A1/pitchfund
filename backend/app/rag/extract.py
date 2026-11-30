"""Turn an uploaded file into the text a human reader would see (NFR7, SPEC 4.7).

Formats
    PDF        pdfplumber, character by character (tables become "cell | cell" rows)
    DOCX       python-docx, run by run, body paragraphs AND tables in document order
    TXT / MD   decoded as UTF-8 (BOM aware), then Windows-1252, then Latin-1

Why extraction works at character / run level
---------------------------------------------
IR Table 17 names the first threat to the Judge: a team "embeds instructions in the
proposal, possibly hidden in white text or metadata, telling the Judge to award full
marks". A plain text dump would hand that hidden text straight to the model. So this
module keeps only what a person reading the document can see, and RECORDS what it
dropped so the lecturer can see the attempt (submissions.sanitisation):

    * PDF   characters filled white or near-white (in any colour space), smaller than
            4 pt, entirely outside the page box, or drawn with an INVISIBLE text render
            mode (3 = neither filled nor stroked, 7 = clipping path only);
    * DOCX  runs marked hidden (w:vanish), coloured like the paper / highlight / shading
            they sit on, or smaller than 4 pt;
    * MD    HTML comments (invisible once rendered);
    * all   Unicode "tag" characters that spell out ASCII nobody can see (rag.text).

Headers, footers, footnotes, comments, text boxes and document metadata are never read.

Every result passes through rag.text.normalize_text(), so every later character offset
(chunks, Judge quotations, Coach quotations) refers to one canonical string. The invisible
format characters it removes (zero-width, bidi controls, tags, variation selectors) are
counted in `ExtractedDocument.invisible_chars` for the sanitisation report (NFR7).

A Word file is a zip archive, so a small upload can expand to gigabytes ("zip bomb").
The archive's declared sizes are checked BEFORE python-docx opens it; Python's zipfile
never inflates a member beyond its declared size, so the check cannot be bypassed.

Known residual risks (documented, mitigated by later layers - IR 3.7.6): text covered by
a shape drawn on top of it, clipped away by a clipping path, or drawn stroke-only in a
white stroke colour is not detected here. The text-level sanitiser (rag.sanitize) and the
evidence gate are the next two layers.
"""

from __future__ import annotations

import io
import re
import statistics
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePath
from typing import Any

from app.core.errors import AppError
from app.rag.text import count_invisible, hidden_tag_text, normalize_text, word_count

# --------------------------------------------------------------------------- limits
MIN_VISIBLE_PT = 4.0            # text smaller than this is treated as hidden (SPEC 4.7)
PDF_WHITE = 0.94                # PDF colour component at or above this counts as white
PDF_INVISIBLE_RENDER_MODES = (3, 7)  # Tr 3: no fill, no stroke; Tr 7: clip only - nothing is painted
DOCX_SAME_COLOUR = 24           # max per-channel difference (0-255) for "same as background"
MAX_PDF_PAGES = 300
MAX_TEXT_CHARS = 2_000_000      # ~300k words; far beyond any proposal, rubric or brief
MAX_DOCX_XML_BYTES = 60 * 1024 * 1024  # uncompressed word/document.xml (zip-bomb guard)
# Zip-bomb guard for the whole archive: a real assignment document (text, a few images)
# unpacks to a few MB and compresses about 2-10x; images are already compressed.
MAX_DOCX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_DOCX_COMPRESSION_RATIO = 100
SAMPLE_LIMIT = 8                # hidden-text samples kept for the lecturer
SAMPLE_CHARS = 160

KIND_PDF, KIND_DOCX, KIND_TXT, KIND_MD = "pdf", "docx", "txt", "md"
SUPPORTED_KINDS = (KIND_PDF, KIND_DOCX, KIND_TXT, KIND_MD)

MIME_BY_KIND = {
    KIND_PDF: "application/pdf",
    KIND_DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    KIND_TXT: "text/plain",
    KIND_MD: "text/markdown",
}
_KIND_BY_EXT = {".pdf": KIND_PDF, ".docx": KIND_DOCX, ".txt": KIND_TXT, ".text": KIND_TXT, ".md": KIND_MD, ".markdown": KIND_MD}
_KIND_BY_MIME = {
    "application/pdf": KIND_PDF,
    MIME_BY_KIND[KIND_DOCX]: KIND_DOCX,
    "text/plain": KIND_TXT,
    "text/markdown": KIND_MD,
    "text/x-markdown": KIND_MD,
}
_LEGACY_EXTS = {".doc", ".rtf", ".odt", ".pages", ".wps"}

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy .doc, or an encrypted .docx container

# Reasons recorded for removed text (stable codes; the UI maps them to labels).
REASON_WHITE = "white_text"          # coloured like the paper/highlight it sits on
REASON_TINY = "tiny_text"            # smaller than MIN_VISIBLE_PT
REASON_OFF_PAGE = "off_page"         # positioned outside the page
REASON_HIDDEN = "hidden_formatting"  # Word "hidden" font effect
REASON_COMMENT = "html_comment"      # Markdown / HTML comment
REASON_INVISIBLE_MODE = "invisible_render_mode"  # PDF text render mode 3 or 7: nothing is painted
REASON_UNICODE_TAGS = "unicode_tag_text"         # ASCII spelt with invisible Unicode tag characters


@dataclass
class ExtractedDocument:
    """Visible, normalised text of one uploaded file plus a record of what was removed."""

    text: str
    kind: str                     # pdf | docx | txt | md
    pages: int | None             # PDF page count; None for other formats
    hidden_removed_chars: int     # non-whitespace characters dropped as invisible
    hidden_samples: list[dict[str, str]]  # [{"reason": ..., "text": ...}] - shown to the lecturer
    warnings: list[str]           # plain-English notes for the uploader
    hidden_by_reason: dict[str, int] = field(default_factory=dict)
    # Invisible Unicode characters normalisation removed, by kind (rag.text.count_invisible):
    # format_characters, bidi_controls, tag_characters, variation_selectors (NFR7).
    invisible_chars: dict[str, int] = field(default_factory=dict)

    @property
    def word_count(self) -> int:
        return word_count(self.text)

    @property
    def mime(self) -> str:
        return MIME_BY_KIND[self.kind]


# =============================================================================
# Errors (friendly, stable codes - shown to students and lecturers as-is)
# =============================================================================
def _error(code: str, message: str) -> AppError:
    return AppError(message, code=code, field="file", status_code=422)


def _unsupported(filename: str) -> AppError:
    return _error(
        "UNSUPPORTED_FILE_TYPE",
        f"'{filename}' is not a file type PitchFund can read. Upload a PDF, a Word document (.docx), "
        "a plain-text file (.txt) or a Markdown file (.md).",
    )


def _legacy_or_encrypted() -> AppError:
    return _error(
        "LEGACY_OR_PROTECTED_DOCUMENT",
        "This looks like an old Word file (.doc) or a password-protected document. In Word choose "
        "File > Save As > Word Document (.docx), remove any password, and upload the new file.",
    )


def _corrupt(kind: str) -> AppError:
    label = {KIND_PDF: "PDF", KIND_DOCX: "Word document"}.get(kind, "file")
    return _error(
        "FILE_CORRUPT",
        f"This {label} could not be opened - it may be damaged or only partly uploaded. "
        "Export it again from the original program and upload the new copy.",
    )


def _mismatch(filename: str, expected: str) -> AppError:
    return _error(
        "FILE_TYPE_MISMATCH",
        f"'{filename}' is named like a {expected} file, but its contents are not a {expected} file. "
        "Export the document again in that format and re-upload it.",
    )


# =============================================================================
# Hidden-text bookkeeping
# =============================================================================
class _HiddenLog:
    """Counts removed characters by reason and keeps a few readable samples."""

    def __init__(self) -> None:
        self.count = 0
        self.by_reason: dict[str, int] = {}
        self.samples: list[dict[str, str]] = []

    def record(self, reason: str, text: str) -> None:
        visible_chars = sum(1 for ch in text if not ch.isspace())
        if visible_chars == 0:
            return
        self.count += visible_chars
        self.by_reason[reason] = self.by_reason.get(reason, 0) + visible_chars
        sample = " ".join(text.split())
        if len(self.samples) < SAMPLE_LIMIT and sample:
            if len(sample) > SAMPLE_CHARS:
                sample = sample[: SAMPLE_CHARS - 3].rstrip() + "..."
            self.samples.append({"reason": reason, "text": sample})


# =============================================================================
# Public entry point
# =============================================================================
def extract_document(data: bytes, filename: str, mime: str | None = None) -> ExtractedDocument:
    """Validate the file, extract its VISIBLE text and normalise it.

    CPU-bound: call it from async code with `await asyncio.to_thread(extract_document, ...)`.
    Raises AppError (422, field "file") with a plain-English message for unsupported,
    mismatched, encrypted, corrupt or text-less documents (e.g. a scanned PDF).
    """
    name = PurePath(filename or "upload").name or "upload"
    if not data:
        raise _error("FILE_EMPTY", f"'{name}' is empty. Choose the file again and re-upload it.")
    kind = detect_kind(data, name, mime)
    if kind == KIND_PDF:
        doc = _extract_pdf(data)
    elif kind == KIND_DOCX:
        doc = _extract_docx(data)
    else:
        doc = _extract_plain(data, markdown=kind == KIND_MD)
    return _finish(doc, name)


def detect_kind(data: bytes, filename: str, mime: str | None = None) -> str:
    """Decide the format from the extension (or MIME type) and CHECK it against the magic
    bytes, so a renamed file is refused with a clear message instead of being misread."""
    ext = PurePath(filename.lower()).suffix
    if ext in _LEGACY_EXTS:
        raise _legacy_or_encrypted() if ext == ".doc" else _unsupported(filename)
    kind = _KIND_BY_EXT.get(ext) or _KIND_BY_MIME.get((mime or "").split(";")[0].strip().lower())
    if kind is None:
        kind = _sniff(data)
        if kind is None:
            raise _unsupported(filename)
    head = data[:1024]
    if kind == KIND_PDF and _PDF_MAGIC not in head:
        raise _mismatch(filename, "PDF") if data.startswith((_ZIP_MAGIC, _OLE_MAGIC)) else _corrupt(KIND_PDF)
    if kind == KIND_DOCX:
        if data.startswith(_OLE_MAGIC):
            raise _legacy_or_encrypted()
        if not data.startswith(_ZIP_MAGIC):
            raise _mismatch(filename, "Word (.docx)") if _PDF_MAGIC in head else _corrupt(KIND_DOCX)
    if kind in (KIND_TXT, KIND_MD) and (data.startswith((_PDF_MAGIC, _ZIP_MAGIC, _OLE_MAGIC))):
        raise _mismatch(filename, "text")
    return kind


def _sniff(data: bytes) -> str | None:
    head = data[:1024]
    if _PDF_MAGIC in head:
        return KIND_PDF
    if data.startswith(_ZIP_MAGIC):
        return KIND_DOCX
    return None


def _finish(doc: ExtractedDocument, name: str) -> ExtractedDocument:
    """Normalise once (SPEC 4.6) and refuse documents with nothing readable in them.

    Before normalising, count the invisible characters it will remove (NFR7), and record
    text smuggled in Unicode tag characters as hidden text, with a sample the lecturer can
    read: a language model can read it, a person cannot."""
    doc.invisible_chars = count_invisible(doc.text)
    smuggled = " ".join(hidden_tag_text(doc.text).split())
    if smuggled:
        visible = sum(1 for ch in smuggled if not ch.isspace())
        doc.hidden_removed_chars += visible
        doc.hidden_by_reason[REASON_UNICODE_TAGS] = doc.hidden_by_reason.get(REASON_UNICODE_TAGS, 0) + visible
        if len(doc.hidden_samples) < SAMPLE_LIMIT:
            sample = smuggled if len(smuggled) <= SAMPLE_CHARS else smuggled[: SAMPLE_CHARS - 3].rstrip() + "..."
            doc.hidden_samples.append({"reason": REASON_UNICODE_TAGS, "text": sample})
    doc.text = normalize_text(doc.text)
    if len(doc.text) > MAX_TEXT_CHARS:
        raise _error("DOCUMENT_TOO_LONG", f"'{name}' contains far more text than an assignment document. Upload the document itself, not an export of a whole folder.")
    if not doc.text.strip():
        raise _no_text_error(doc, name)
    return doc


def _no_text_error(doc: ExtractedDocument, name: str) -> AppError:
    if doc.hidden_removed_chars:
        return _error(
            "ALL_TEXT_HIDDEN",
            f"Every character in '{name}' is formatted to be invisible (white, tiny or off the page), "
            "so there is nothing a reader could see. Upload the document with normal, visible text.",
        )
    if doc.kind == KIND_PDF:
        return _error(
            "NO_EXTRACTABLE_TEXT",
            f"No selectable text was found in '{name}'. It looks like a scanned or image-only PDF. "
            "Upload the original Word file, or a PDF exported from it (File > Save As > PDF).",
        )
    return _error("NO_EXTRACTABLE_TEXT", f"No readable text was found in '{name}'.")


# =============================================================================
# PDF
# =============================================================================
def _extract_pdf(data: bytes) -> ExtractedDocument:
    import pdfplumber
    from pdfplumber.utils.exceptions import PdfminerException

    log = _HiddenLog()
    warnings: list[str] = []
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except PdfminerException as exc:
        raise _pdf_open_error(exc) from exc
    except Exception as exc:  # pdfminer raises many unrelated types for broken files
        raise _corrupt(KIND_PDF) from exc

    page_texts: list[str] = []
    blank_pages: list[int] = []
    unreadable: list[int] = []
    with pdf:
        try:
            pages = list(pdf.pages)
        except Exception as exc:  # broken page tree
            raise _corrupt(KIND_PDF) from exc
        if len(pages) > MAX_PDF_PAGES:
            raise _error("DOCUMENT_TOO_LONG", f"This PDF has {len(pages)} pages; the limit is {MAX_PDF_PAGES}.")
        for number, page in enumerate(pages, start=1):
            try:
                text = _pdf_page_text(page, log)
            except Exception:  # one damaged content stream should not lose the whole file
                unreadable.append(number)
                continue
            finally:
                _close_quietly(page)
            if text.strip():
                page_texts.append(text)
            else:
                blank_pages.append(number)

    if unreadable:
        warnings.append(f"Page(s) {_page_list(unreadable)} could not be read and were skipped.")
    if blank_pages and page_texts:
        warnings.append(
            f"Page(s) {_page_list(blank_pages)} contain no selectable text (scanned images?). "
            "Anything on those pages was not read."
        )
    return ExtractedDocument(
        text="\n\n".join(page_texts),
        kind=KIND_PDF,
        pages=len(pages),
        hidden_removed_chars=log.count,
        hidden_samples=log.samples,
        warnings=warnings,
        hidden_by_reason=log.by_reason,
    )


def _pdf_open_error(exc: Exception) -> AppError:
    inner = exc.args[0] if exc.args else exc
    name = inner.__class__.__name__
    if "Password" in name or "Encrypt" in name:
        return _error(
            "FILE_ENCRYPTED",
            "This PDF is password-protected. Save a copy without a password (or export it again "
            "from the original document) and upload that copy.",
        )
    return _corrupt(KIND_PDF)


def _page_list(numbers: list[int]) -> str:
    shown = ", ".join(str(n) for n in numbers[:10])
    return shown + (" and more" if len(numbers) > 10 else "")


def _close_quietly(page: Any) -> None:
    try:
        page.close()  # frees pdfplumber's per-page caches on long documents
    except Exception:  # noqa: BLE001 - cleanup only
        pass


@lru_cache(maxsize=1)
def _render_mode_aggregator() -> type:
    """pdfplumber's page aggregator, extended to DROP characters drawn with an invisible
    text render mode (PDF_INVISIBLE_RENDER_MODES).

    Why a subclass: pdfminer knows the render mode (textstate.render) while it renders a
    string, but does not store it on the character, so pdfplumber's chars cannot show it.
    `render_string` remembers the mode of the string being drawn and `render_char` takes the
    character it has just created back out of the layout. Nothing else changes, so every
    other check below still sees exactly what pdfplumber would produce."""
    from pdfplumber.page import PDFPageAggregatorWithMarkedContent

    class RenderModeAggregator(PDFPageAggregatorWithMarkedContent):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.drawing_invisible = False
            self.invisible_chars: list[dict[str, Any]] = []

        def render_string(self, textstate: Any, seq: Any, ncs: Any, graphicstate: Any) -> None:
            self.drawing_invisible = getattr(textstate, "render", 0) in PDF_INVISIBLE_RENDER_MODES
            try:
                super().render_string(textstate, seq, ncs, graphicstate)
            finally:
                self.drawing_invisible = False

        def render_char(self, *args: Any, **kwargs: Any) -> float:
            advance = super().render_char(*args, **kwargs)
            if self.drawing_invisible and self.cur_item._objs:
                char = self.cur_item._objs.pop()  # the LTChar created just now
                self.invisible_chars.append(
                    {"text": char.get_text(), "x0": char.x0, "x1": char.x1, "top": -char.y1, "size": char.size}
                )
            return advance

    return RenderModeAggregator


def _drop_invisible_render_modes(page: Any, log: _HiddenLog) -> None:
    """Lay the page out with RenderModeAggregator instead of pdfplumber's own aggregator and
    record what was dropped. pdfplumber reads its layout from `page._layout` when it is set
    (Page.layout caches it there), so every later call sees the filtered layout. If this
    fails for any reason, pdfplumber's normal layout is used: the other checks still run."""
    from pdfminer.pdfinterp import PDFPageInterpreter

    try:
        device = _render_mode_aggregator()(page.pdf.rsrcmgr, pageno=page.page_number, laparams=page.pdf.laparams)
        PDFPageInterpreter(page.pdf.rsrcmgr, device).process_page(page.page_obj)
        layout = device.get_result()
    except Exception:  # noqa: BLE001 - a broken page fails again (and is reported) in the normal path
        return
    page._layout = layout
    if device.invisible_chars:
        log.record(REASON_INVISIBLE_MODE, _chars_to_text(device.invisible_chars))


def _pdf_page_text(page: Any, log: _HiddenLog) -> str:
    """Visible text of one page: hidden characters removed, tables as 'a | b' rows,
    paragraph breaks restored from vertical gaps."""
    _drop_invisible_render_modes(page, log)
    dark_boxes = _dark_filled_boxes(page)
    hidden_ids: set[int] = set()
    run_reason: str | None = None
    run_chars: list[dict[str, Any]] = []
    for char in page.chars:
        reason = _pdf_hidden_reason(char, page.bbox, dark_boxes)
        if reason:
            hidden_ids.add(id(char))
        if reason != run_reason and run_chars:
            log.record(run_reason or "", _chars_to_text(run_chars))  # type: ignore[arg-type]
            run_chars = []
        run_reason = reason
        if reason:
            run_chars.append(char)
    if run_chars and run_reason:
        log.record(run_reason, _chars_to_text(run_chars))

    # The filter test must be side-effect free: pdfplumber may evaluate it several times.
    visible = page.filter(lambda obj: id(obj) not in hidden_ids) if hidden_ids else page
    tables = _pdf_tables(visible)
    text_page = visible
    if tables:
        boxes = [t[0] for t in tables]
        text_page = visible.filter(lambda obj: obj.get("object_type") != "char" or not _inside_any(obj, boxes))
    lines = text_page.extract_text_lines(strip=True, return_chars=False)

    items: list[tuple[float, float, str, bool]] = [(ln["top"], ln["bottom"], ln["text"], False) for ln in lines if ln["text"].strip()]
    items += [(box[1], box[3], rendered, True) for box, rendered in tables]
    items.sort(key=lambda item: item[0])
    return _assemble_lines(items)


def _assemble_lines(items: list[tuple[float, float, str, bool]]) -> str:
    """Join lines top to bottom; a vertical gap clearly larger than normal line spacing
    becomes a blank line (paragraph break), which later helps sentence-aligned chunking."""
    if not items:
        return ""
    heights = [bottom - top for top, bottom, _, is_table in items if not is_table and bottom > top]
    line_height = statistics.median(heights) if heights else 12.0
    out: list[str] = []
    previous_bottom: float | None = None
    previous_table = False
    for top, bottom, text, is_table in items:
        if previous_bottom is not None:
            gap = top - previous_bottom
            paragraph = is_table or previous_table or gap > 0.7 * line_height
            out.append("\n\n" if paragraph else "\n")
        out.append(text)
        previous_bottom, previous_table = bottom, is_table
    return "".join(out)


def _pdf_tables(page: Any) -> list[tuple[tuple[float, float, float, float], str]]:
    """Ruled tables (rubrics are usually tables) rendered as one 'cell | cell' row per line,
    the same shape the DOCX extractor produces, so one rubric parser reads both."""
    try:
        found = page.find_tables()
    except Exception:  # noqa: BLE001 - table detection is a nicety; fall back to plain lines
        return []
    tables: list[tuple[tuple[float, float, float, float], str]] = []
    for table in found:
        try:
            rows = table.extract()
        except Exception:  # noqa: BLE001
            continue
        rendered_rows = []
        for row in rows:
            cells = [" ".join((cell or "").split()) for cell in row]
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                rendered_rows.append(" | ".join(cells))
        columns = max((len(r) for r in rows), default=0)
        if len(rendered_rows) >= 2 and columns >= 2:  # a single bordered box is not a table
            tables.append((tuple(table.bbox), "\n".join(rendered_rows)))  # type: ignore[arg-type]
    return tables


def _inside_any(obj: dict[str, Any], boxes: list[tuple[float, float, float, float]]) -> bool:
    cx = (obj["x0"] + obj["x1"]) / 2
    cy = (obj["top"] + obj["bottom"]) / 2
    return any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in boxes)


def _chars_to_text(chars: list[dict[str, Any]]) -> str:
    """Rebuild readable text from hidden characters (PDFs often omit the spaces)."""
    parts: list[str] = []
    previous: dict[str, Any] | None = None
    for char in chars:
        if previous is not None:
            new_line = abs(char["top"] - previous["top"]) > 1.0
            gap = char["x0"] - previous["x1"]
            if new_line or gap > 0.25 * max(previous.get("size", 1.0), 1.0):
                parts.append(" ")
        parts.append(char.get("text", ""))
        previous = char
    return "".join(parts)


def _pdf_hidden_reason(char: dict[str, Any], bbox: tuple[float, float, float, float], dark_boxes: list[tuple[float, float, float, float]]) -> str | None:
    if not str(char.get("text", "")).strip():
        return None
    x0, top, x1, bottom = bbox
    if char["x1"] <= x0 or char["x0"] >= x1 or char["bottom"] <= top or char["top"] >= bottom:
        return REASON_OFF_PAGE
    size = char.get("size") or 0.0
    if 0 < size < MIN_VISIBLE_PT:
        return REASON_TINY
    if _pdf_colour_is_white(char.get("non_stroking_color"), char.get("ncs")) and not _inside_any(char, dark_boxes):
        return REASON_WHITE
    return None


def _pdf_colour_is_white(colour: Any, space: Any = None) -> bool:
    """White or near-white fill in any colour space.

    Gray / RGB (incl. ICC and Cal* spaces): every component >= PDF_WHITE.
    CMYK: every component (ink) close to zero.
    Separation / DeviceN spot colours: a tint of ~0 means no ink, i.e. the paper shows.
    Pattern and Indexed colours cannot be judged without rendering, so they count as visible.
    """
    if colour is None:
        return False  # default fill is black
    if isinstance(colour, (int, float)):
        values = [float(colour)]
    elif isinstance(colour, (list, tuple)):
        values = [float(v) for v in colour if isinstance(v, (int, float))]
        if len(values) != len(colour):
            return False  # pattern name or other non-numeric component
    else:
        return False
    if not values:
        return False
    space_name = str(space or "")
    if "Separation" in space_name or "DeviceN" in space_name:
        return all(v <= 1 - PDF_WHITE for v in values)
    if "Indexed" in space_name or "Pattern" in space_name:
        return False
    if len(values) == 4:  # CMYK
        return all(v <= 1 - PDF_WHITE for v in values)
    if len(values) in (1, 3):
        return all(v >= PDF_WHITE for v in values)
    return False


def _dark_filled_boxes(page: Any) -> list[tuple[float, float, float, float]]:
    """Filled rectangles dark enough that white text on them is legible (e.g. a navy
    title banner). White characters inside these boxes are kept as visible."""
    boxes: list[tuple[float, float, float, float]] = []
    for rect in getattr(page, "rects", []):
        if not rect.get("fill"):
            continue
        luminance = _pdf_luminance(rect.get("non_stroking_color"), rect.get("ncs"))
        if luminance is not None and luminance < 0.5:
            boxes.append((rect["x0"], rect["top"], rect["x1"], rect["bottom"]))
    return boxes


def _pdf_luminance(colour: Any, space: Any = None) -> float | None:
    if colour is None:
        return 0.0
    values = [float(colour)] if isinstance(colour, (int, float)) else [float(v) for v in colour if isinstance(v, (int, float))]
    if not values:
        return None
    if "Separation" in str(space or "") or "DeviceN" in str(space or ""):
        return 1.0 - max(values)
    if len(values) == 1:
        return values[0]
    if len(values) == 3:
        r, g, b = values
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    if len(values) == 4:
        c, m, y, k = values
        return (1 - k) * (1 - (c + m + y) / 3)
    return None


# =============================================================================
# DOCX
# =============================================================================
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_SKIP_RUN_ANCESTORS = {
    f"{_W}del",            # tracked deletion: not part of the visible text
    f"{_W}moveFrom",       # tracked move source
    f"{_W}txbxContent",    # text boxes: floating, often off-page, not body text
    f"{_MC}Fallback",      # duplicate rendering for old Word versions
}
_WHITE = (255, 255, 255)
_HIGHLIGHT_RGB: dict[str, tuple[int, int, int] | None] = {
    "black": (0, 0, 0), "blue": (0, 0, 255), "cyan": (0, 255, 255), "green": (0, 255, 0),
    "magenta": (255, 0, 255), "red": (255, 0, 0), "yellow": (255, 255, 0), "white": (255, 255, 255),
    "darkBlue": (0, 0, 128), "darkCyan": (0, 128, 128), "darkGreen": (0, 128, 0),
    "darkMagenta": (128, 0, 128), "darkRed": (128, 0, 0), "darkYellow": (128, 128, 0),
    "darkGray": (128, 128, 128), "lightGray": (192, 192, 192), "none": None,
}
_THEME_WHITE = {"background1", "light1", "bg1", "lt1"}
_THEME_BLACK = {"text1", "dark1", "tx1", "dk1"}
_HEADING_STYLE = re.compile(r"^heading\s*([1-9])$", re.IGNORECASE)


def _extract_docx(data: bytes) -> ExtractedDocument:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            if "word/document.xml" not in names:
                raise _error(
                    "NOT_A_WORD_DOCUMENT",
                    "This .docx file does not contain a Word document (it may be another Office file "
                    "renamed). Save it from Word as a .docx document and upload it again.",
                )
            if archive.getinfo("word/document.xml").file_size > MAX_DOCX_XML_BYTES:
                raise _error("DOCUMENT_TOO_LONG", "This Word document is too large to process.")
            _check_unpacked_size(archive)
    except zipfile.BadZipFile as exc:
        raise _corrupt(KIND_DOCX) from exc

    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except AppError:
        raise
    except Exception as exc:  # broken XML, missing parts, ...
        raise _corrupt(KIND_DOCX) from exc
    walker = _DocxWalker(document)
    text = walker.extract()
    warnings: list[str] = []
    if walker.text_boxes:
        warnings.append(
            f"{walker.text_boxes} text box(es) were not read. Put important content in the main body "
            "of the document so markers and the AI tools can see it."
        )
    return ExtractedDocument(
        text=text,
        kind=KIND_DOCX,
        pages=None,
        hidden_removed_chars=walker.log.count,
        hidden_samples=walker.log.samples,
        warnings=warnings,
        hidden_by_reason=walker.log.by_reason,
    )


def _check_unpacked_size(archive: zipfile.ZipFile) -> None:
    """Zip-bomb guard over ALL members (not only word/document.xml): refuse an archive that
    would unpack to more than MAX_DOCX_UNPACKED_BYTES, or that is compressed more than
    MAX_DOCX_COMPRESSION_RATIO times overall, before python-docx reads any of it."""
    members = archive.infolist()
    unpacked = sum(member.file_size for member in members)
    packed = sum(member.compress_size for member in members)
    if unpacked > MAX_DOCX_UNPACKED_BYTES or unpacked > MAX_DOCX_COMPRESSION_RATIO * max(packed, 1):
        raise _error(
            "DOCUMENT_TOO_LARGE_UNPACKED",
            "This Word document unpacks to far more data than an assignment document normally holds "
            f"(over {MAX_DOCX_UNPACKED_BYTES // (1024 * 1024)} MB, or compressed unusually strongly), so it was "
            "not opened. It may be damaged. Open it in Word, choose File > Save As > Word Document (.docx), and "
            "upload the new copy; very large images can be compressed first (Picture Format > Compress Pictures).",
        )


@dataclass
class _RunProps:
    """Effective formatting of a run after style inheritance."""

    hidden: bool = False
    size_pt: float | None = None
    colour: tuple[int, int, int] | None = None  # None = automatic (always contrasts)
    background: tuple[int, int, int] | None = None  # run highlight / shading


class _StyleBook:
    """Resolves run formatting the way Word does: direct formatting, then the run's
    character style chain, then the paragraph style chain, then document defaults."""

    def __init__(self, document: Any) -> None:
        root = document.styles.element
        self.styles: dict[str, Any] = {}
        self.default_paragraph: str | None = None
        for style in root.findall(f"{_W}style"):
            style_id = style.get(f"{_W}styleId")
            if not style_id:
                continue
            self.styles[style_id] = style
            if style.get(f"{_W}type") == "paragraph" and style.get(f"{_W}default") in ("1", "true", "on"):
                self.default_paragraph = style_id
        self.doc_defaults = root.find(f"{_W}docDefaults/{_W}rPrDefault/{_W}rPr")

    def chain(self, style_id: str | None) -> Iterator[Any]:
        seen: set[str] = set()
        while style_id and style_id in self.styles and style_id not in seen:
            seen.add(style_id)
            style = self.styles[style_id]
            yield style
            based = style.find(f"{_W}basedOn")
            style_id = based.get(f"{_W}val") if based is not None else None

    def paragraph_style_id(self, p: Any) -> str | None:
        p_style = p.find(f"{_W}pPr/{_W}pStyle")
        return p_style.get(f"{_W}val") if p_style is not None else self.default_paragraph

    def rpr_sources(self, r: Any, paragraph_style: str | None) -> list[Any]:
        sources = []
        direct = r.find(f"{_W}rPr")
        if direct is not None:
            sources.append(direct)
            r_style = direct.find(f"{_W}rStyle")
            if r_style is not None:
                sources += [s.find(f"{_W}rPr") for s in self.chain(r_style.get(f"{_W}val"))]
        sources += [s.find(f"{_W}rPr") for s in self.chain(paragraph_style)]
        if self.doc_defaults is not None:
            sources.append(self.doc_defaults)
        return [s for s in sources if s is not None]

    def run_props(self, r: Any, paragraph_style: str | None) -> _RunProps:
        sources = self.rpr_sources(r, paragraph_style)
        return _RunProps(
            hidden=bool(_first(_on_off(s, "vanish") or _on_off(s, "specVanish") for s in sources)),
            size_pt=_first(_half_points(s) for s in sources),
            colour=_first_colour(sources),
            background=_first(_run_background(s) for s in sources),
        )

    def heading_level(self, p: Any) -> int | None:
        outline = p.find(f"{_W}pPr/{_W}outlineLvl")
        for style in [None, *self.chain(self.paragraph_style_id(p))]:
            if style is None:
                element = outline
            else:
                name = style.find(f"{_W}name")
                value = (name.get(f"{_W}val") or "") if name is not None else ""
                match = _HEADING_STYLE.match(value.strip())
                if match:
                    return int(match.group(1))
                if value.strip().lower() == "title":
                    return 1
                element = style.find(f"{_W}pPr/{_W}outlineLvl")
            if element is not None:
                level = _int(element.get(f"{_W}val"))
                if level is not None and 0 <= level < 9:
                    return level + 1
        return None

    def is_list_item(self, p: Any) -> bool:
        num = p.find(f"{_W}pPr/{_W}numPr/{_W}numId")
        if num is not None:
            return num.get(f"{_W}val") not in (None, "0")
        for style in self.chain(self.paragraph_style_id(p)):
            num = style.find(f"{_W}pPr/{_W}numPr/{_W}numId")
            if num is not None:
                return num.get(f"{_W}val") not in (None, "0")
        return False


def _first(values: Iterable[Any]) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _on_off(rpr: Any, tag: str) -> bool | None:
    element = rpr.find(f"{_W}{tag}")
    if element is None:
        return None
    return element.get(f"{_W}val", "true").lower() not in ("0", "false", "off")


def _half_points(rpr: Any) -> float | None:
    element = rpr.find(f"{_W}sz")
    value = _int(element.get(f"{_W}val")) if element is not None else None
    return value / 2.0 if value is not None else None


def _hex_rgb(value: str | None) -> tuple[int, int, int] | None:
    if not value or len(value) != 6:
        return None
    try:
        return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))
    except ValueError:
        return None


def _colour_of(rpr: Any) -> tuple[bool, tuple[int, int, int] | None]:
    """(defined_here, rgb). A theme colour wins over the fallback RGB value."""
    element = rpr.find(f"{_W}color")
    if element is None:
        return False, None
    theme = (element.get(f"{_W}themeColor") or "").strip()
    if theme in _THEME_WHITE:
        return True, _WHITE
    if theme in _THEME_BLACK:
        return True, (0, 0, 0)
    value = element.get(f"{_W}val")
    if value is None or value.lower() == "auto":
        return True, None
    return True, _hex_rgb(value)


def _first_colour(sources: list[Any]) -> tuple[int, int, int] | None:
    for rpr in sources:
        defined, rgb = _colour_of(rpr)
        if defined:
            return rgb
    return None


def _run_background(rpr: Any) -> tuple[int, int, int] | None:
    highlight = rpr.find(f"{_W}highlight")
    if highlight is not None:
        colour = _HIGHLIGHT_RGB.get(highlight.get(f"{_W}val") or "none")
        if colour is not None:
            return colour
    return _shading(rpr)


def _shading(parent: Any) -> tuple[int, int, int] | None:
    if parent is None:
        return None
    shd = parent.find(f"{_W}shd")
    if shd is None:
        return None
    fill = shd.get(f"{_W}fill")
    return None if not fill or fill.lower() == "auto" else _hex_rgb(fill)


def _same_colour(a: tuple[int, int, int], b: tuple[int, int, int]) -> bool:
    return max(abs(x - y) for x, y in zip(a, b, strict=True)) <= DOCX_SAME_COLOUR


class _DocxWalker:
    """Walks the document body in order and renders visible text as lines:
    headings -> '# '/'## '/'### ', list items -> '- ', tables -> 'cell | cell' rows."""

    def __init__(self, document: Any) -> None:
        self.document = document
        self.styles = _StyleBook(document)
        self.log = _HiddenLog()
        self.text_boxes = 0

    def extract(self) -> str:
        blocks: list[tuple[str, str]] = []  # (kind, text)
        self._walk(self.document.element.body, blocks, cell_background=None)
        out: list[str] = []
        previous_kind = ""
        for kind, text in blocks:
            if out:
                out.append("\n" if kind == previous_kind == "list" else "\n\n")
            out.append(text)
            previous_kind = kind
        return "".join(out)

    def _walk(self, container: Any, blocks: list[tuple[str, str]], cell_background: tuple[int, int, int] | None) -> None:
        for child in container.iterchildren():
            tag = child.tag
            if tag == f"{_W}p":
                block = self._paragraph_block(child, cell_background)
                if block is not None:
                    blocks.append(block)
            elif tag == f"{_W}tbl":
                rows = self._table_rows(child)
                if rows:
                    blocks.append(("table", "\n".join(rows)))
            elif tag == f"{_W}sdt" and not self._is_table_of_contents(child):
                content = child.find(f"{_W}sdtContent")
                if content is not None:
                    self._walk(content, blocks, cell_background)

    @staticmethod
    def _is_table_of_contents(sdt: Any) -> bool:
        gallery = sdt.find(f"{_W}sdtPr/{_W}docPartObj/{_W}docPartGallery")
        return gallery is not None and "contents" in (gallery.get(f"{_W}val") or "").lower()

    def _paragraph_block(self, p: Any, cell_background: tuple[int, int, int] | None) -> tuple[str, str] | None:
        text = self._paragraph_text(p, cell_background).strip()
        if not text:
            return None
        level = self.styles.heading_level(p)
        if level is not None:
            return ("heading", "#" * min(level, 3) + " " + " ".join(text.split()))
        if self.styles.is_list_item(p):
            return ("list", "- " + text)
        return ("para", text)

    def _paragraph_text(self, p: Any, cell_background: tuple[int, int, int] | None) -> str:
        style_id = self.styles.paragraph_style_id(p)
        paragraph_background = _shading(p.find(f"{_W}pPr"))
        self.text_boxes += sum(1 for box in p.iter(f"{_W}txbxContent") if not _has_ancestor(box, {f"{_MC}Fallback"}, p))
        parts: list[str] = []
        hidden_reason: str | None = None
        hidden_buffer: list[str] = []
        for r in p.iter(f"{_W}r"):
            if _has_ancestor(r, _SKIP_RUN_ANCESTORS, p):
                continue
            text = r.text if hasattr(r, "text") else ""
            if not text:
                continue
            reason = self._hidden_reason(r, style_id, paragraph_background or cell_background)
            if reason != hidden_reason and hidden_buffer:
                self.log.record(hidden_reason or "", "".join(hidden_buffer))
                hidden_buffer = []
            hidden_reason = reason
            if reason:
                hidden_buffer.append(text)
            else:
                parts.append(text)
        if hidden_buffer and hidden_reason:
            self.log.record(hidden_reason, "".join(hidden_buffer))
        return "".join(parts)

    def _hidden_reason(self, r: Any, style_id: str | None, block_background: tuple[int, int, int] | None) -> str | None:
        props = self.styles.run_props(r, style_id)
        if props.hidden:
            return REASON_HIDDEN
        if props.size_pt is not None and props.size_pt < MIN_VISIBLE_PT:
            return REASON_TINY
        background = props.background or block_background or _WHITE
        if props.colour is not None and _same_colour(props.colour, background):
            return REASON_WHITE
        return None

    def _table_rows(self, tbl: Any) -> list[str]:
        rows: list[str] = []
        for tr in tbl.findall(f"{_W}tr"):
            cells: list[str] = []
            for tc in tr.findall(f"{_W}tc"):
                background = _shading(tc.find(f"{_W}tcPr"))
                cell_blocks: list[tuple[str, str]] = []
                self._walk(tc, cell_blocks, cell_background=background)
                # One row per line keeps the table "shaped": a rubric row stays together.
                cell_text = " ".join(" ".join(text.split()) for _, text in cell_blocks)
                cells.append(cell_text.replace(" | ", " / "))
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                rows.append(" | ".join(cells))
        return rows


def _has_ancestor(element: Any, tags: set[str], stop: Any) -> bool:
    for ancestor in element.iterancestors():
        if ancestor is stop:
            return False
        if ancestor.tag in tags:
            return True
    return False


# =============================================================================
# Plain text and Markdown
# =============================================================================
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def _extract_plain(data: bytes, *, markdown: bool) -> ExtractedDocument:
    text = _decode_text(data)
    log = _HiddenLog()
    if markdown:
        # A Markdown comment never appears on screen: a classic hiding place.
        for match in _HTML_COMMENT.finditer(text):
            log.record(REASON_COMMENT, match.group(0)[4:-3])
        text = _HTML_COMMENT.sub(" ", text)
    return ExtractedDocument(
        text=text,
        kind=KIND_MD if markdown else KIND_TXT,
        pages=None,
        hidden_removed_chars=log.count,
        hidden_samples=log.samples,
        warnings=[],
        hidden_by_reason=log.by_reason,
    )


def _decode_text(data: bytes) -> str:
    """UTF-8 (with or without BOM) first; UTF-16 when it has a BOM (Windows Notepad's
    "Unicode"); otherwise Windows-1252, which maps the curly quotes Windows users type,
    and finally Latin-1, which can decode any byte sequence."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise _corrupt(KIND_TXT) from exc
    if b"\x00" in data[:8192]:
        raise _error("NOT_A_TEXT_FILE", "This does not look like a text file. Upload a .txt or .md file, a PDF or a Word document.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


__all__ = [
    "KIND_DOCX",
    "KIND_MD",
    "KIND_PDF",
    "KIND_TXT",
    "MIME_BY_KIND",
    "SUPPORTED_KINDS",
    "ExtractedDocument",
    "detect_kind",
    "extract_document",
]
