"""PDF version of the draft/report (download). The Office MCP remains the editable-file path."""

from __future__ import annotations

import re
from datetime import date
from html import escape
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (HRFlowable, KeepTogether, ListFlowable, ListItem, PageBreak, Paragraph,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

INK = colors.HexColor("#1f2d40")
NAVY = colors.HexColor("#14233a")
BLUE = colors.HexColor("#375dba")
MUTED = colors.HexColor("#69788b")
GOLD = colors.HexColor("#dfb870")
LINE = colors.HexColor("#e2e8f0")
GREEN = colors.HexColor("#2f7d4f")

TEXT = {
    "de": {"eyebrow": "ENTWURF · ZUR PRÜFUNG", "created": "Erstellt am", "sources": "Quellen", "page": "Seite",
           "of": "von", "footer": "Clause Studio · Entwurf – keine Rechtsberatung"},
    "en": {"eyebrow": "DRAFT · FOR REVIEW", "created": "Created on", "sources": "Sources", "page": "Page",
           "of": "of", "footer": "Clause Studio · Draft – not legal advice"},
}


def _fonts() -> dict[str, str]:
    """Arial for text and Georgia for titles on Windows, DejaVu on Linux, Helvetica/Times as fallback."""
    families = {
        "sans": [("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/ariali.ttf"),
                 ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf")],
        "serif": [("C:/Windows/Fonts/georgia.ttf", "C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/georgiai.ttf"),
                  ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf")],
    }
    out = {"sans": "Helvetica", "sans-bold": "Helvetica-Bold", "sans-italic": "Helvetica-Oblique",
           "serif": "Times-Roman", "serif-bold": "Times-Bold"}
    for family, candidates in families.items():
        for regular, bold, italic in candidates:
            if all(Path(p).is_file() for p in (regular, bold, italic)):
                name = f"App{family.title()}"
                if name not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont(name, regular))
                    pdfmetrics.registerFont(TTFont(name + "-Bold", bold))
                    pdfmetrics.registerFont(TTFont(name + "-Italic", italic))
                    pdfmetrics.registerFontFamily(name, normal=name, bold=name + "-Bold", italic=name + "-Italic",
                                                  boldItalic=name + "-Bold")
                out[family], out[family + "-bold"], out[family + "-italic"] = name, name + "-Bold", name + "-Italic"
                break
    return out


def _cited(text: str) -> str:
    """Escape text and turn ' [3]' markers into blue superscripts."""
    html = escape(str(text or "")).replace("\n", "<br/>")
    return re.sub(r"\s*\[(\d+)\]", lambda m: f'<super><font color="#375dba" size="7">{m.group(1)}</font></super>', html)


def _numbered_canvas(labels: dict[str, str], font: str):
    class NumberedCanvas(rl_canvas.Canvas):
        """Two-pass canvas so the footer can say 'Seite x von y'."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self._footer(total)
                super().showPage()
            super().save()

        def _footer(self, total: int) -> None:
            width, _ = A4
            self.setStrokeColor(LINE)
            self.setLineWidth(0.6)
            self.line(22 * mm, 16 * mm, width - 22 * mm, 16 * mm)
            self.setFont(font, 7.5)
            self.setFillColor(MUTED)
            self.drawString(22 * mm, 11 * mm, labels["footer"])
            self.drawRightString(width - 22 * mm, 11 * mm, f"{labels['page']} {self._pageNumber} {labels['of']} {total}")

    return NumberedCanvas


def render_pdf(path: Path, title: str, blocks: list[dict[str, Any]], citations: list[dict[str, Any]],
               lang: str = "de", labels_override: dict[str, str] | None = None, plain: bool = False) -> None:
    """plain=True: a document to use as it is (e.g. the final contract): no eyebrow, date line or branding,
    footer with page numbers only."""
    f = _fonts()
    labels = {**TEXT.get(lang, TEXT["de"]), **(labels_override or {})}
    eyebrow = ParagraphStyle("Eyebrow", fontName=f["sans-bold"], fontSize=7.5, leading=10, textColor=MUTED,
                             spaceAfter=6, charSpace=1.2)
    title_style = ParagraphStyle("Title", fontName=f["serif"], fontSize=22, leading=27, textColor=NAVY,
                                 alignment=TA_LEFT, spaceAfter=4)
    meta = ParagraphStyle("Meta", fontName=f["sans"], fontSize=8.5, leading=12, textColor=MUTED, spaceAfter=8)
    h2 = ParagraphStyle("H2", fontName=f["sans-bold"], fontSize=9, leading=12, textColor=BLUE,
                        spaceBefore=16, spaceAfter=3, charSpace=0.8)
    body = ParagraphStyle("Body", fontName=f["sans"], fontSize=10, leading=15.2, textColor=INK,
                          alignment=TA_JUSTIFY, spaceAfter=7)
    bullet = ParagraphStyle("Bullet", parent=body, spaceAfter=3, alignment=TA_LEFT)
    quote = ParagraphStyle("Quote", parent=body, fontName=f["serif-italic"] if "serif-italic" in f else f["serif"],
                           textColor=colors.HexColor("#3c4b5e"), leftIndent=10, alignment=TA_LEFT)
    note = ParagraphStyle("Note", fontName=f["sans"], fontSize=8.5, leading=12.5, textColor=colors.HexColor("#5b6b7f"))
    src = ParagraphStyle("Src", fontName=f["sans"], fontSize=8.5, leading=12, textColor=colors.HexColor("#3c4b5e"),
                         spaceAfter=1)
    src_quote = ParagraphStyle("SrcQuote", parent=src, fontName=f.get("sans-italic", f["sans"]), textColor=MUTED,
                               spaceAfter=7)

    # contract styles (plain documents): the contract's own title, clause headings and body text
    c_title = ParagraphStyle("CTitle", fontName=f["serif"], fontSize=18, leading=23, textColor=NAVY, alignment=TA_CENTER,
                             spaceAfter=4)
    c_h1 = ParagraphStyle("CH1", fontName=f["sans-bold"], fontSize=11, leading=15, textColor=NAVY, spaceBefore=13,
                          spaceAfter=4, keepWithNext=1)
    c_h2 = ParagraphStyle("CH2", fontName=f["sans-bold"], fontSize=10, leading=14, textColor=INK, spaceBefore=9,
                          spaceAfter=3, keepWithNext=1)
    c_center = ParagraphStyle("CCenter", parent=body, alignment=TA_CENTER)
    c_cell = ParagraphStyle("CCell", parent=body, alignment=TA_LEFT, spaceAfter=0)

    def section_heading(text: str) -> list[Any]:
        return [Paragraph(escape(str(text).upper()), h2),  # upper first: "&#x27;".upper() is not a valid entity
                HRFlowable(width="100%", thickness=0.6, color=LINE, spaceBefore=0, spaceAfter=7)]

    if plain:
        labels["footer"] = labels_override.get("footer", "") if labels_override else ""
    story: list[Any] = ([Paragraph(escape(title), title_style), Spacer(1, 10)] if title else []) if plain else [
        Paragraph(labels["eyebrow"], eyebrow),
        Paragraph(escape(title), title_style),
        Paragraph(f"{labels['created']} {date.today().strftime('%d.%m.%Y')}", meta),
        HRFlowable(width="18%", thickness=2, color=GOLD, hAlign="LEFT", spaceBefore=2, spaceAfter=10),
    ]
    for block in blocks[:400]:
        typ = block.get("type")
        if typ == "heading" and plain:
            story.append(Paragraph(escape(str(block.get("text", ""))), c_h1))
        elif typ == "heading":
            story.extend(section_heading(block.get("text", "")))
        elif typ == "title":
            story.append(Paragraph(escape(str(block.get("text", ""))), c_title))
        elif typ == "h1":
            story.append(Paragraph(escape(str(block.get("text", ""))), c_h1))
        elif typ == "h2":
            story.append(Paragraph(escape(str(block.get("text", ""))), c_h2))
        elif typ == "spacer":
            story.append(Spacer(1, 8))
        elif typ == "cells":  # e.g. the signature block: columns side by side, lines kept
            rows = [[Paragraph("<br/>".join(escape(x) for x in str(cell).splitlines()), c_cell) for cell in row]
                    for row in block.get("rows", [])[:60] if row]
            if rows:
                story.append(Spacer(1, 10))
                story.append(Table(rows, colWidths=[f"{100 / max(len(r) for r in rows):.0f}%"] * max(len(r) for r in rows),
                                   style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                                     ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 14)])))
        elif typ == "paragraph":
            text = _cited(block.get("text", ""))
            story.append(Paragraph(f"<b>{text}</b>" if block.get("bold") else text,
                                   c_center if block.get("align") == "center" else body))
        elif typ == "quote":
            story.append(Table([[Paragraph(_cited(block.get("text", "")), quote)]], colWidths=["100%"],
                               style=TableStyle([("LINEBEFORE", (0, 0), (0, -1), 2.5, GOLD),
                                                 ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fbf8f1")),
                                                 ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 6),
                                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 6)])))
            story.append(Spacer(1, 6))
        elif typ == "stamp":  # lawyer approval: green, bold, framed
            story.append(Table([[Paragraph(f"<b>{escape(str(block.get('text', '')))}</b>", ParagraphStyle(
                "Stamp", parent=body, textColor=colors.HexColor("#1f6b43"), alignment=TA_LEFT, spaceAfter=0))]],
                colWidths=["100%"], style=TableStyle([
                    ("BOX", (0, 0), (-1, -1), 1.2, colors.HexColor("#5aa77b")),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#e9f6ee")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                    ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9)])))
            story.append(Spacer(1, 4))
        elif typ == "callout":
            story.append(Spacer(1, 8))
            story.append(Table([[Paragraph(_cited(block.get("text", "")), note)]], colWidths=["100%"],
                               style=TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4f6f9")),
                                                 ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                                                 ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)])))
        elif typ == "bullets":
            items = [ListItem(Paragraph(_cited(i.get("text", "") if isinstance(i, dict) else i), bullet), leftIndent=14)
                     for i in block.get("items", [])[:100]]
            story.append(ListFlowable(items, bulletType="1" if block.get("numbered") else "bullet",
                                      start=None if block.get("numbered") else "•", bulletFontSize=8,
                                      bulletColor=BLUE, leftIndent=14, spaceAfter=6))
        elif typ == "table":
            table = block.get("table", {})
            rows = [table.get("columns", [])] + table.get("rows", [])[:100]
            if rows and rows[0]:
                t = Table([[Paragraph(_cited(cell), bullet) for cell in row] for row in rows], repeatRows=1)
                t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f8")),
                                       ("GRID", (0, 0), (-1, -1), .4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
                story.append(t)
        elif typ == "page_break":
            story.append(PageBreak())
    if citations:
        story.extend(section_heading(labels["sources"]))
        for n, s in enumerate(citations[:40], 1):
            label = s.get("label") or s.get("title") or s.get("law") or "Source"
            url = s.get("url") or s.get("citation_url") or ""
            attribution = s.get("attribution") or ("Datenquelle: RIS" if "ris.bka.gv.at" in url else "")
            line = f'<font color="#375dba"><b>{n}</b></font>&nbsp;&nbsp;<b>{escape(label)}</b>'
            if attribution:
                line += f'&nbsp;&nbsp;<font color="#2f7d4f" size="7.5">{escape(attribution)}</font>'
            if url:
                line += f'<br/><font color="#375dba" size="7.5"><link href="{escape(url)}">{escape(url)}</link></font>'
            parts = [Paragraph(line, src)]
            parts.append(Paragraph(f"„{escape(s['quote'])}“", src_quote) if s.get("quote") else Spacer(1, 6))
            story.append(KeepTogether(parts))
    doc = SimpleDocTemplate(str(path), pagesize=A4, rightMargin=22 * mm, leftMargin=22 * mm,
                            topMargin=20 * mm, bottomMargin=24 * mm, title=title, author="Clause Studio")
    doc.build(story, canvasmaker=_numbered_canvas(labels, f["sans"]))
