"""The final contract as a real document, not a text dump.

For a Word upload the approved changes are written into the customer's own .docx: only the changed words are
replaced, inside the runs that held them, so headings, styles, numbering, tables and the signature block stay as
they were. The PDF is then drawn from that document's structure (title, headings, paragraphs, tables).

For PDF or text uploads (no editable original) the structure is recovered from the text: numbered clause titles
become headings and signature lines keep their place.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterator

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph


def body_items(doc: Any) -> Iterator[tuple[str, Any]]:
    """Paragraphs and tables in document order (python-docx lists them separately)."""
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            yield "p", Paragraph(child, doc)
        elif tag == "tbl":
            yield "t", Table(child, doc)


def _cell_text(cell: Any) -> str:
    return "\n".join(p.text for p in cell.paragraphs).strip()


def docx_text(path: Path) -> str:
    """Text of a Word file for indexing and for the agent, tables included, in reading order."""
    out = []
    for kind, item in body_items(Document(path)):
        if kind == "p":
            if item.text.strip():
                out.append(item.text)
        else:
            for row in item.rows:
                cells = list(dict.fromkeys(_cell_text(c) for c in row.cells if _cell_text(c)))  # merged cells repeat
                if cells:
                    out.append(" | ".join(c.replace("\n", " / ") for c in cells))
    return "\n".join(out)


def _all_paragraphs(doc: Any) -> Iterator[Any]:
    for kind, item in body_items(doc):
        if kind == "p":
            yield item
        else:
            for row in item.rows:
                for cell in row.cells:
                    yield from cell.paragraphs


def _pattern(old: str) -> re.Pattern[str]:
    words = old.split()
    return re.compile(r"\s+".join(re.escape(w) for w in words)) if words else re.compile(r"(?!)")


def replace_in_paragraph(par: Any, old: str, new: str) -> bool:
    """Replace `old` by `new` inside the runs that hold it; the formatting of the first touched run is kept."""
    runs = par.runs
    full = "".join(r.text for r in runs)
    m = _pattern(old).search(full)
    if not m:
        return False
    start, end, pos, first = m.start(), m.end(), 0, True
    for r in runs:
        rs, rend = pos, pos + len(r.text)
        pos = rend
        if rend <= start or rs >= end:
            continue
        a, b = max(start, rs) - rs, min(end, rend) - rs
        if first:
            r.text = r.text[:a] + new + r.text[b:]
            first = False
        else:
            r.text = r.text[:a] + r.text[b:]
    return True


def apply_to_docx(src: Path, dst: Path, changes: list[tuple[str, str]]) -> list[str]:
    """Write `src` with the changes to `dst`. Returns the old passages that could not be found (left unchanged)."""
    doc = Document(src)
    missed = []
    for old, new in changes:
        if not any(replace_in_paragraph(p, old, new) for p in _all_paragraphs(doc)):
            missed.append(old)
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(dst)
    return missed


def docx_blocks(path: Path) -> list[dict[str, Any]]:
    """The document's structure as PDF blocks: title, headings, paragraphs, empty lines, tables."""
    blocks: list[dict[str, Any]] = []
    for kind, item in body_items(Document(path)):
        if kind == "t":
            rows = [[_cell_text(c) for c in row.cells] for row in item.rows]
            rows = [list(dict.fromkeys(r)) if len(set(r)) < len(r) else r for r in rows]  # merged cells repeat
            if any(any(c for c in r) for r in rows):
                blocks.append({"type": "cells", "rows": rows})
            continue
        text, style = item.text, (item.style.name if item.style is not None else "") or ""
        if not text.strip():
            if blocks and blocks[-1]["type"] != "spacer":
                blocks.append({"type": "spacer"})
            continue
        if style == "Title":
            blocks.append({"type": "title", "text": text})
        elif style.startswith("Heading 1"):
            blocks.append({"type": "h1", "text": text})
        elif style.startswith("Heading"):
            blocks.append({"type": "h2", "text": text})
        elif style.startswith("List"):
            blocks.append({"type": "bullets", "items": [text]})
        else:
            centered = item.alignment == 1
            bold = all(r.bold for r in item.runs if r.text.strip()) and any(r.text.strip() for r in item.runs)
            if not any(x["type"] == "title" for x in blocks) and not any(x["type"] in {"h1", "h2"} for x in blocks)                     and (centered or bold) and len(text) < 100 and text.upper() == text:
                blocks.append({"type": "title", "text": text})
            else:
                blocks.append({"type": "paragraph", "text": text, "align": "center" if centered else None, "bold": bold})
    while blocks and blocks[-1]["type"] == "spacer":
        blocks.pop()
    return blocks


HEADING = re.compile(r"^(?:\d{1,2}\.|§\s*\d+[a-z]?|Article\s+\d+|Artikel\s+\d+|Schedule\s+\d+|Anhang\s+\d+|Annex\s+\w+)\s+\S.{0,70}$", re.I)


def text_blocks(text: str) -> list[dict[str, Any]]:
    """Structure from plain text (PDF/TXT originals): a short all-caps first line is the title, short numbered
    lines without a full stop are clause headings, signature lines stay on their own lines."""
    blocks: list[dict[str, Any]] = []
    lines = [ln.rstrip() for ln in text.split("\n")]
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            if blocks and blocks[-1]["type"] != "spacer":
                blocks.append({"type": "spacer"})
            continue
        if not blocks and len(s) < 90 and s.upper() == s and any(ch.isalpha() for ch in s):
            blocks.append({"type": "title", "text": s})
        elif HEADING.match(s) and not s.endswith((".", ";", ",")) and len(s) < 80:
            blocks.append({"type": "h1", "text": s})
        else:
            blocks.append({"type": "paragraph", "text": " ".join(s.split())})
    return blocks
