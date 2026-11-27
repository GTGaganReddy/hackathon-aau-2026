"""Document -> elements for the Bubble ImprovedChunker.

The Bubble RAG gets elements from Unstructured/Docling ({type, text, page_number, metadata}).
Here PyMuPDF produces the same shape locally: headings are detected from font size/boldness,
list items from their markers, so the chunker can split by section and keep page numbers.
"""

from __future__ import annotations

import re
import statistics
from pathlib import Path
from typing import Any

import pymupdf as fitz

LIST_RE = re.compile(r"^\s*(?:[•\-–▪◦*]|\(?[a-zA-Z0-9]{1,3}[\).]|\d{1,3}\.)\s+")


def _pdf_elements(path: Path) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    sizes: list[float] = []
    with fitz.open(path) as pdf:
        for page_no, page in enumerate(pdf, 1):
            for block in page.get_text("dict", sort=True).get("blocks", []):
                if block.get("type") != 0:  # 0 = text block
                    continue
                lines, span_sizes, bold = [], [], []
                for line in block.get("lines", []):
                    text = "".join(span.get("text", "") for span in line.get("spans", []))
                    if text.strip():
                        lines.append(text.strip())
                    for span in line.get("spans", []):
                        if span.get("text", "").strip():
                            span_sizes.append(float(span.get("size", 0)))
                            bold.append(bool(int(span.get("flags", 0)) & 16))
                text = "\n".join(lines).strip()
                if not text:
                    continue
                size = max(span_sizes) if span_sizes else 0.0
                sizes.extend(span_sizes)
                blocks.append({"text": text, "page_number": page_no, "size": size,
                               "bold": bool(bold) and all(bold), "lines": len(lines)})
    body = statistics.median(sizes) if sizes else 10.0
    elements = []
    for b in blocks:
        text = b["text"]
        short = len(text) <= 150 and b["lines"] <= 3
        if short and (b["size"] >= body * 1.15 or b["bold"]) and not text.endswith((".", ",", ";")):
            etype = "Title"
        elif LIST_RE.match(text):
            etype = "ListItem"
        else:
            etype = "NarrativeText"
        elements.append({"type": etype, "text": text, "page_number": b["page_number"],
                         "metadata": {"page_number": b["page_number"], "font_size": round(b["size"], 1)}})
    return elements


def _docx_elements(path: Path) -> list[dict[str, Any]]:
    from docx import Document

    out = []
    for p in Document(path).paragraphs:
        text = p.text.strip()
        if not text:
            continue
        style = (p.style.name if p.style is not None else "").lower()
        etype = "Title" if style.startswith(("heading", "title", "überschrift")) else (
            "ListItem" if "list" in style else "NarrativeText")
        out.append({"type": etype, "text": text, "page_number": 1, "metadata": {"page_number": 1}})
    return out


def _text_elements(path: Path) -> list[dict[str, Any]]:
    out = []
    for para in re.split(r"\n\s*\n", path.read_text(encoding="utf-8", errors="replace")):
        text = para.strip()
        if not text:
            continue
        etype = "Title" if text.startswith("#") or (len(text) < 100 and "\n" not in text and not text.endswith(".")) else "NarrativeText"
        out.append({"type": etype, "text": text.lstrip("# "), "page_number": 1, "metadata": {"page_number": 1}})
    return out


def extract_elements(path: Path) -> tuple[list[dict[str, Any]], int]:
    """Returns (elements, page_count)."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        with fitz.open(path) as pdf:
            pages = len(pdf)
        return _pdf_elements(path), pages
    if suffix == ".docx":
        return _docx_elements(path), 1
    if suffix in {".txt", ".md"}:
        return _text_elements(path), 1
    raise ValueError("Supported library formats: PDF, DOCX, TXT, MD")
