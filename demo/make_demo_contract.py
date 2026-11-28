"""Builds the demo contract: demo/FitLife_Membership_Agreement.docx (a fictional gym membership in Klagenfurt).

Most clauses are fair; seven are planted problems a consumer-law review should find:
  4.3 price increase at the studio's discretion        KSchG § 6 Abs. 1 Z 5 · Directive 93/13 Annex 1(l)
  5.2 notice only by registered letter                  KSchG § 6 Abs. 1 Z 4
  5.4 automatic renewal, silence counts as consent      KSchG § 6 Abs. 1 Z 2 · Annex 1(h)
  6.2 no liability even for personal injury             KSchG § 6 Abs. 1 Z 9 · Annex 1(a)
  7.2 fees remain due while the studio is closed        ABGB § 879 Abs. 3
  9.1 arbitration instead of the courts                 KSchG § 6 Abs. 2 Z 7 · Annex 1(q)
  9.2 exclusive court in Vienna                         KSchG § 14 Abs. 1
Run:  .venv\\Scripts\\python.exe demo\\make_demo_contract.py
"""

from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

NAVY = RGBColor(0x17, 0x26, 0x3C)
MUTED = RGBColor(0x5F, 0x6F, 0x84)


def shade(cell, hex_fill: str) -> None:
    tc = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tc.append(shd)


def build(path: Path) -> None:
    doc = Document()
    sec = doc.sections[0]
    sec.top_margin, sec.bottom_margin, sec.left_margin, sec.right_margin = Cm(2.2), Cm(2.2), Cm(2.4), Cm(2.4)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10.5)
    normal.paragraph_format.space_after = Pt(5)
    for name, size in (("Heading 1", 12), ("Heading 2", 10.5)):
        st = doc.styles[name]
        st.font.name, st.font.size, st.font.color.rgb, st.font.bold = "Calibri", Pt(size), NAVY, True
        st.paragraph_format.space_before, st.paragraph_format.space_after = Pt(12), Pt(4)

    head = sec.header.paragraphs[0]
    head.text = "FitLife Studio Klagenfurt GmbH · Membership Agreement"
    head.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    head.runs[0].font.size, head.runs[0].font.color.rgb = Pt(8), MUTED

    t = doc.add_paragraph()
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = t.add_run("MEMBERSHIP AGREEMENT")
    r.bold, r.font.size, r.font.color.rgb = True, Pt(18), NAVY
    s = doc.add_paragraph()
    s.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = s.add_run("Premium Membership · Contract no. FL-2026-04817")
    r.italic, r.font.color.rgb = True, MUTED

    doc.add_heading("1. Parties", level=1)
    parties = doc.add_table(rows=2, cols=2)
    parties.style = "Table Grid"
    parties.alignment = WD_TABLE_ALIGNMENT.CENTER
    rows = [("Studio", "FitLife Studio Klagenfurt GmbH, Völkermarkter Ring 21, 9020 Klagenfurt am Wörthersee, "
                       "FN 512874d, represented by its managing director Thomas Gruber (the \"Studio\")"),
            ("Member", "Anna Muster, born 3 May 1996, Bahnhofstraße 12/4, 9020 Klagenfurt am Wörthersee, "
                       "acting as a private person (the \"Member\")")]
    for i, (k, v) in enumerate(rows):
        parties.cell(i, 0).text, parties.cell(i, 1).text = k, v
        shade(parties.cell(i, 0), "EEF2F8")
        parties.cell(i, 0).paragraphs[0].runs[0].bold = True
        parties.cell(i, 0).width, parties.cell(i, 1).width = Cm(3), Cm(13)
    doc.add_paragraph()
    doc.add_paragraph("This Agreement was concluded in Klagenfurt am Wörthersee on 15 November 2026.")

    clauses = [
        ("2. Subject of the Agreement", [
            "2.1 The Studio grants the Member access to the training areas, the group courses listed on the "
            "Studio's timetable and the sauna during the opening hours.",
            "2.2 The opening hours are Monday to Friday 6:00 to 22:00 and Saturday, Sunday and public holidays 8:00 "
            "to 20:00."]),
        ("3. Term", [
            "3.1 The membership starts on 1 December 2026 and is concluded for a minimum term of twelve (12) months.",
            "3.2 The Member may use the Studio from the start date once the first monthly fee has been paid."]),
        ("4. Fees and Payment", [
            "4.1 The monthly membership fee is EUR 59.90 including VAT. A one-time registration fee of EUR 29.00 "
            "is due on signature.",
            "4.2 Fees are collected monthly in advance by SEPA direct debit on the first business day of each month.",
            "4.3 The Studio is entitled to increase the monthly fee at any time at its own discretion. The new fee "
            "applies from the month following the announcement on the Studio's notice board.",
            "4.4 If a direct debit is returned, the Studio may charge the bank fees actually incurred."]),
        ("5. Termination and Renewal", [
            "5.1 Either party may terminate the membership with effect from the end of the minimum term.",
            "5.2 A termination by the Member is only effective if sent by registered letter to the Studio's "
            "address. Termination by e-mail, letter or in person at the reception is excluded.",
            "5.3 The Member may terminate without notice for good cause, in particular for a long-term illness "
            "confirmed by a medical certificate.",
            "5.4 If the Member does not terminate at least three (3) months before the end of the term, the "
            "membership is extended automatically by a further twelve (12) months. The Member's silence counts "
            "as consent to the extension; the Studio is not obliged to remind the Member."]),
        ("6. Liability", [
            "6.1 The Member uses the equipment and facilities in accordance with the instructions of the staff.",
            "6.2 The Studio accepts no liability for any damage or injury suffered by the Member on the premises, "
            "including personal injury, regardless of the cause.",
            "6.3 Lockers are provided free of charge. The Member should not leave valuables in the changing rooms."]),
        ("7. Interruptions", [
            "7.1 The Member may pause the membership for up to two (2) months per year for travel or illness; "
            "the term is extended accordingly.",
            "7.2 If the Studio is closed for renovation, maintenance or for reasons for which the Studio is "
            "responsible, the monthly fees remain due in full and no refund or extension is granted."]),
        ("8. Data Protection", [
            "8.1 The Studio processes the Member's personal data only to perform this Agreement and in accordance "
            "with the GDPR. Details are set out in the privacy notice handed over on signature."]),
        ("9. Disputes", [
            "9.1 All disputes arising from this Agreement shall be decided exclusively by an arbitral tribunal "
            "appointed by the Studio. Recourse to the ordinary courts is excluded.",
            "9.2 To the extent that court proceedings are nevertheless admissible, the court in Vienna, Innere "
            "Stadt, shall have exclusive jurisdiction.",
            "9.3 This Agreement is governed by Austrian law."]),
        ("10. Final Provisions", [
            "10.1 Changes and additions to this Agreement must be made in writing.",
            "10.2 Should a provision of this Agreement be invalid, the remaining provisions remain in force."]),
    ]
    for heading, paras in clauses:
        doc.add_heading(heading, level=1)
        for p in paras:
            doc.add_paragraph(p)

    doc.add_heading("11. Signatures", level=1)
    doc.add_paragraph("Klagenfurt am Wörthersee, 15 November 2026")
    doc.add_paragraph()
    sig = doc.add_table(rows=1, cols=2)
    sig.cell(0, 0).text = "______________________________\nFitLife Studio Klagenfurt GmbH\nThomas Gruber, Managing Director\n(Studio)"
    sig.cell(0, 1).text = "______________________________\nAnna Muster\n(Member)"
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "FitLife_Membership_Agreement.docx"
    build(out)
    print(out)
