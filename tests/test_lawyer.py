"""Lawyer review: customer request -> lawyer opens -> approves (verified PDF) or requests changes."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.main as main
from app.store import Store

DRAFT = {
    "title": "Clause review: Gym membership",
    "blocks": [{"type": "heading", "text": "Result"}, {"type": "paragraph", "text": "Clause 2 is not binding. [1]", "cites": [1]},
               {"type": "callout", "text": "Automatically generated. Not legal advice."}],
    "citations": [{"id": "t1-c1", "type": "ris", "label": "KSchG § 6 Abs. 1 Z 5 (Fassung 2024-03-01)", "url": "https://www.ris.bka.gv.at/x",
                   "quote": "höheres Entgelt", "attribution": "Datenquelle: RIS (CC BY 4.0)"}],
    "findings": [{"n": 1, "file_id": "f1", "page": 2, "start": 0, "end": 10, "quote": "Das Studio", "clause": "2",
                  "title": "Price increase", "issue": "One-sided.", "cite": ["t1-c1"]}],
}


class LawyerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.patches = [patch.object(main, "DATA", self.root), patch.object(main, "store", self.store)]
        for p in self.patches:
            p.start()
        self.client = TestClient(main.app)
        self.sid = self.store.create_session()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def _with_draft(self):
        (self.root / self.sid / "draft.json").write_text(json.dumps(DRAFT), encoding="utf-8")

    def test_no_review_no_request(self):
        r = self.client.post(f"/api/sessions/{self.sid}/lawyer", json={"note": "x"})
        self.assertEqual(r.status_code, 400)

    def test_full_flow_approve(self):
        self._with_draft()
        self.assertIsNone(self.client.get(f"/api/sessions/{self.sid}/lawyer").json())
        c = self.client.post(f"/api/sessions/{self.sid}/lawyer", json={"note": "Can I cancel?", "lang": "en", "notary": True}).json()
        self.assertEqual(c["status"], "waiting")
        self.assertTrue(c["notary"])
        self.assertEqual(self.client.post(f"/api/sessions/{self.sid}/lawyer", json={}).status_code, 400)  # one open case

        listed = self.client.get("/api/lawyer/cases").json()
        self.assertEqual([x["id"] for x in listed], [c["id"]])
        full = self.client.get(f"/api/lawyer/cases/{c['id']}").json()
        self.assertEqual(full["snapshot"]["findings"][0]["clause"], "2")
        self.assertTrue(full["notary"] and listed[0]["notary"])
        self.assertEqual(self.client.get(f"/api/sessions/{self.sid}/lawyer").json()["status"], "in_review")
        self.assertEqual(self.client.get(f"/api/sessions/{self.sid}/verified.pdf").status_code, 404)
        self.assertEqual(self.client.get(f"/api/sessions/{self.sid}/contract.pdf").status_code, 404)

        r = self.client.post(f"/api/lawyer/cases/{c['id']}/decision", json={
            "decision": "approved", "name": "Mag. Anna Huber", "note": "I agree with the review.",
            "finding_notes": {"1": {"verdict": "agree", "note": "Clearly void."}, "99": {"verdict": "agree"}}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["lawyer"]["finding_notes"], {"1": {"verdict": "agree", "note": "Clearly void.", "text": ""}})
        status = self.client.get(f"/api/sessions/{self.sid}/lawyer").json()
        self.assertEqual((status["status"], status["lawyer_name"]), ("approved", "Mag. Anna Huber"))
        pdf = self.client.get(f"/api/sessions/{self.sid}/verified.pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        # decided cases cannot be decided again
        again = self.client.post(f"/api/lawyer/cases/{c['id']}/decision", json={"decision": "changes_requested", "name": "X", "note": "y"})
        self.assertEqual(again.status_code, 400)
        # after a decision the customer may ask again (e.g. after changing clauses)
        self.assertEqual(self.client.post(f"/api/sessions/{self.sid}/lawyer", json={}).status_code, 200)

    def test_changes_requested_and_name_required(self):
        self._with_draft()
        c = self.client.post(f"/api/sessions/{self.sid}/lawyer", json={}).json()
        self.assertEqual(self.client.post(f"/api/lawyer/cases/{c['id']}/decision",
                                          json={"decision": "approved", "name": " ", "note": ""}).status_code, 400)
        self.assertFalse(c["notary"])  # not asked -> no notary
        r = self.client.post(f"/api/lawyer/cases/{c['id']}/decision",
                             json={"decision": "changes_requested", "name": "Dr. Lena Gruber", "note": "Clause 2 is fine for B2B."})
        self.assertEqual(r.json()["status"], "changes_requested")
        status = self.client.get(f"/api/sessions/{self.sid}/lawyer").json()
        self.assertEqual(status["lawyer_note"], "Clause 2 is fine for B2B.")
        self.assertEqual(self.client.get(f"/api/sessions/{self.sid}/verified.pdf").status_code, 404)

    def test_lawyer_edits_flags_and_contract_as_approved(self):
        import pymupdf as fitz
        pdf = fitz.open()
        pdf.new_page().insert_text((72, 72), "1. Vertragsbeginn am 1. März.")
        page2 = pdf.new_page()
        page2.insert_text((72, 72), "2. Das Studio darf den Beitrag jederzeit erhöhen.")
        page2.insert_text((72, 100), "3. Streitigkeiten entscheidet ein Schiedsgericht.")
        f = self.store.add_file(self.sid, "vertrag.pdf", pdf.tobytes())
        text = self.client.get(f"/api/sessions/{self.sid}/files/{f['id']}/text").json()["pages"][1]["text"]
        a, b = text.index("Das Studio"), text.index("erhöhen.") + len("erhöhen")
        c0, c1 = text.index("ein Schiedsgericht"), text.index("Schiedsgericht") + len("Schiedsgericht")
        draft = dict(DRAFT, findings=[
            {**DRAFT["findings"][0], "file_id": f["id"], "start": a, "end": b, "quote": text[a:b],
             "revision": {"text": "Das Studio darf den Beitrag nur nach dem VPI anpassen", "note": "", "cite": []}},
            {"n": 2, "file_id": f["id"], "page": 2, "start": c0, "end": c1, "quote": text[c0:c1], "clause": "3",
             "title": "Arbitration", "issue": "x", "cite": ["t1-c1"]}])
        (self.root / self.sid / "draft.json").write_text(json.dumps(draft), encoding="utf-8")
        case = self.client.post(f"/api/sessions/{self.sid}/lawyer", json={}).json()

        # autosave: unknown flags dropped, unchanged wording is not an edit
        work = self.client.put(f"/api/lawyer/cases/{case['id']}/work", json={"finding_notes": {
            "1": {"verdict": "agree"}, "2": {"verdict": "agree", "text": "das zuständige Gericht"},
            "7": {"verdict": "agree"}}}).json()["work"]
        self.assertEqual(set(work), {"1", "2"})
        self.assertEqual(self.client.get(f"/api/lawyer/cases/{case['id']}").json()["work"]["2"]["text"], "das zuständige Gericht")

        self.client.post(f"/api/lawyer/cases/{case['id']}/decision", json={
            "decision": "approved", "name": "Mag. Anna Huber", "note": "",
            "finding_notes": {"1": {"verdict": "agree"}, "2": {"verdict": "agree", "text": "das zuständige Gericht"}}})
        out = fitz.open(stream=self.client.get(f"/api/sessions/{self.sid}/verified.pdf").content, filetype="pdf")
        body = " ".join(" ".join(p.get_text().split()) for p in out)
        self.assertIn("CONTRACT AS APPROVED", body)
        self.assertIn("Das Studio darf den Beitrag nur nach dem VPI anpassen", body)   # approved AI wording
        self.assertIn("entscheidet das zuständige Gericht", body)                     # the lawyer's own wording
        self.assertNotIn("jederzeit erhöhen", body)
        # the final contract: only the contract with the approved changes, ready to use
        final = self.client.get(f"/api/sessions/{self.sid}/contract.pdf")
        self.assertEqual(final.status_code, 200)
        self.assertIn("vertrag_final.pdf", final.headers["content-disposition"])
        text = " ".join(" ".join(p.get_text().split()) for p in fitz.open(stream=final.content, filetype="pdf"))
        self.assertIn("1. Vertragsbeginn am 1. März.", text)
        self.assertIn("Das Studio darf den Beitrag nur nach dem VPI anpassen", text)
        self.assertIn("entscheidet das zuständige Gericht", text)
        for absent in ("LAWYER", "VERIFIED", "Sources", "SOURCES", "Mag. Anna Huber", "jederzeit erhöhen", "DRAFT"):
            self.assertNotIn(absent, text)

    def test_lawyer_chat_uses_the_agent_and_verifies_sources(self):
        self._with_draft()
        case = self.client.post(f"/api/sessions/{self.sid}/lawyer", json={}).json()
        seen = {}

        async def fake_model(provider, store, sid, system, prompt, run_id):
            seen["prompt"] = json.loads(prompt)
            return json.dumps({"reply": "Yes, void.", "citations": [{"id": "c1", "type": "ris", "law": "KSchG",
                               "paragraph": "6", "quote": "never fetched"}],
                               "suggestion": {"n": 1, "text": "Neue Fassung"}})

        with patch.object(main, "run_model", fake_model):
            r = self.client.post(f"/api/lawyer/cases/{case['id']}/chat", json={"message": "Is flag 1 right?", "focus": 1})
        self.assertEqual(r.status_code, 200, r.text)
        msg = r.json()["message"]
        self.assertEqual((msg["text"], msg["suggestion"]), ("Yes, void.", {"n": 1, "text": "Neue Fassung"}))
        self.assertEqual(msg["sources"], [])          # a citation that was never fetched is not shown as a source
        self.assertEqual(msg["unverified"], 1)
        self.assertEqual(seen["prompt"]["selected_flag"]["n"], 1)
        self.assertEqual([m["role"] for m in r.json()["chat"]], ["lawyer", "assistant"])
        self.assertEqual(self.client.get(f"/api/sessions/{self.sid}/lawyer").json()["status"], "waiting")  # chat doesn't decide

    def _drafted_case(self):
        draft = {"title": "Contract draft: Rental agreement", "citations": [
            {"id": "t1-c1", "type": "ris", "label": "ABGB § 1100", "url": "https://www.ris.bka.gv.at/y", "quote": "Zins"}],
            "findings": [], "blocks": [
                {"type": "heading", "text": "Parties"},
                {"type": "paragraph", "text": "Landlord: AA GmbH, [registered address]. Tenant: [full name].",
                 "facts": [{"name": "counterparty", "label": "Business / counterparty", "value": "AA GmbH",
                            "source": {"type": "user", "said": "AA GmbH is the landlord"}}]},
                {"type": "heading", "text": "Rent"},
                {"type": "paragraph", "text": "The rent is EUR 1,500 per month and may be raised by the landlord at any time. [1]", "cites": [1]},
                {"type": "bullets", "items": ["Deposit: six monthly rents.", "Keys: [●]"]},
                {"type": "callout", "text": "Draft. Not legal advice."}]}
        (self.root / self.sid / "draft.json").write_text(json.dumps(draft), encoding="utf-8")
        return self.client.post(f"/api/sessions/{self.sid}/lawyer", json={"lang": "en"}).json()

    def test_drafted_contract_report_without_ai(self):
        case = self._drafted_case()
        full = self.client.get(f"/api/lawyer/cases/{case['id']}").json()
        pages = full["draft_pages"]
        self.assertEqual([p["heading"] for p in pages], ["Parties", "Rent", "Rent"])
        self.assertEqual(pages[2]["text"], "• Deposit: six monthly rents.\n• Keys: [●]")
        self.assertNotIn("[1]", pages[1]["text"])                                    # citation markers stripped
        r = full["draft_report"]
        self.assertEqual([x["token"] for x in r["placeholders"]], ["[registered address]", "[full name]", "[●]"])
        self.assertEqual(r["facts"][0]["value"], "AA GmbH")
        self.assertEqual(r["facts"][0]["used_in"], ["Parties"])
        self.assertEqual([x["laws"] for x in r["backed"]], [["ABGB § 1100"]])
        self.assertEqual(len(r["unbacked"]), 2)

    def test_check_draft_flags_verified_and_editable(self):
        case = self._drafted_case()

        async def fake_model(provider, store, sid, system, prompt, run_id):
            as_of = json.loads(prompt)["law_date"]
            from app import evidence
            evidence.log(store.root, sid, run_id, {"type": "ris", "law": "ABGB", "paragraph": "1100", "as_of": as_of,
                                                   "url": "https://www.ris.bka.gv.at/y", "text": "Der Zins ist vereinbart.", "segments": []})
            return json.dumps({"reply": "Two points.", "citations": [{"id": "c1", "type": "ris", "law": "ABGB", "paragraph": "1100", "quote": "Der Zins ist vereinbart"}],
                               "findings": [
                                   {"clause": "Rent", "title": "Raise at any time", "file_id": "draft", "page": 2,
                                    "quote": "may be raised by the landlord at any time", "issue": "One-sided.", "cite": ["c1"]},
                                   {"clause": "Deposit", "title": "Deposit", "file_id": "draft", "page": 3,
                                    "quote": "Deposit: six monthly rents", "issue": "High.", "cite": ["c1"]},
                                   {"clause": "X", "title": "Invented", "file_id": "draft", "page": 2,
                                    "quote": "not in the draft at all", "issue": "x", "cite": ["c1"]}]})

        async def fake_check(provider, system, prompt):
            return json.dumps({"results": [{"id": "f1", "verdict": "partial", "reason": "Only partly."},
                                           {"id": "f2", "verdict": "unsupported", "reason": "Quote is about rent, not deposits."}]})

        with patch.object(main, "run_model", fake_model), patch.object(main, "run_plain", fake_check):
            r = self.client.post(f"/api/lawyer/cases/{case['id']}/check-draft", json={})
        self.assertEqual(r.status_code, 200, r.text)
        review = r.json()["draft_review"]
        self.assertEqual([f["title"] for f in review["findings"]], ["Raise at any time"])  # invented + unsupported dropped
        flag = review["findings"][0]
        self.assertEqual((flag["n"], flag["file_id"], flag["page"], flag["support"]), (1, "draft", 2, "partial"))
        self.assertEqual(review["dropped"], 2)
        self.assertEqual([c["id"] for c in review["citations"]], flag["cite"])

        # the lawyer edits that flag; the verified PDF carries the approved draft with the new wording
        self.client.post(f"/api/lawyer/cases/{case['id']}/decision", json={
            "decision": "approved", "name": "Mag. Anna Huber", "note": "",
            "finding_notes": {"1": {"verdict": "agree", "text": "may be adjusted once a year in line with the CPI"}}})
        import pymupdf as fitz
        pdf = fitz.open(stream=self.client.get(f"/api/sessions/{self.sid}/verified.pdf").content, filetype="pdf")
        body = " ".join(" ".join(p.get_text().split()) for p in pdf)
        self.assertIn("may be adjusted once a year in line with the CPI", body)
        self.assertNotIn("raised by the landlord at any time", body)
        self.assertIn("CONTRACT AS APPROVED", body)
        final = fitz.open(stream=self.client.get(f"/api/sessions/{self.sid}/contract.pdf").content, filetype="pdf")
        text = " ".join(" ".join(p.get_text().split()) for p in final)
        self.assertTrue(text.startswith("Rental agreement"))                         # "Contract draft:" prefix dropped
        self.assertIn("Parties", text)                                             # contract-style heading
        self.assertIn("may be adjusted once a year in line with the CPI", text)
        self.assertNotIn("Not legal advice", text)                                  # the AI disclaimer is not in the contract
        self.assertNotIn("Mag. Anna Huber", text)
        # a decided case cannot be checked again
        self.assertEqual(self.client.post(f"/api/lawyer/cases/{case['id']}/check-draft", json={}).status_code, 400)

    def test_word_upload_final_contract_keeps_layout_and_signature_table(self):
        import io
        import pymupdf as fitz
        from docx import Document
        doc = Document()
        doc.add_heading("Clause 6 Price", level=1)
        p = doc.add_paragraph("6.4 The Contractor ")
        p.add_run("may revise this hourly rate at any time").bold = False
        p.add_run(" by giving notice.")
        doc.add_paragraph("Place: Klagenfurt")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "______________\nAlpenByte GmbH\n(Contractor)"
        table.cell(0, 1).text = "______________\nLena Beispiel\n(Customer)"
        buf = io.BytesIO(); doc.save(buf)
        f = self.store.add_file(self.sid, "agreement.docx", buf.getvalue())
        text = self.client.get(f"/api/sessions/{self.sid}/files/{f['id']}/text").json()["pages"][0]["text"]
        self.assertIn("Lena Beispiel", text)                                      # the signature table is read now
        q = "may revise this hourly rate at any time"
        a = text.index(q)
        draft = dict(DRAFT, findings=[{**DRAFT["findings"][0], "file_id": f["id"], "page": 1, "start": a, "end": a + len(q), "quote": q}])
        (self.root / self.sid / "draft.json").write_text(json.dumps(draft), encoding="utf-8")
        case = self.client.post(f"/api/sessions/{self.sid}/lawyer", json={}).json()
        self.client.post(f"/api/lawyer/cases/{case['id']}/decision", json={
            "decision": "approved", "name": "Mag. Anna Huber", "note": "",
            "finding_notes": {"1": {"verdict": "agree", "text": "may adjust this hourly rate once a year in line with the CPI"}}})
        self.assertTrue(self.client.get(f"/api/sessions/{self.sid}/lawyer").json()["final_docx"])
        word = self.client.get(f"/api/sessions/{self.sid}/contract.docx")
        self.assertEqual(word.status_code, 200)
        out = Document(io.BytesIO(word.content))
        self.assertEqual(out.paragraphs[0].style.name, "Heading 1")                 # headings keep their style
        self.assertEqual(out.paragraphs[1].text, "6.4 The Contractor may adjust this hourly rate once a year in line with the CPI by giving notice.")
        self.assertEqual(len(out.tables), 1)                                       # signature table kept
        self.assertIn("Lena Beispiel", out.tables[0].cell(0, 1).text)
        pdf = fitz.open(stream=self.client.get(f"/api/sessions/{self.sid}/contract.pdf").content, filetype="pdf")
        body = " ".join(" ".join(pg.get_text().split()) for pg in pdf)
        self.assertIn("once a year in line with the CPI", body)
        self.assertIn("______________ AlpenByte GmbH (Contractor)", body)           # signature lines with names
        self.assertNotIn("at any time", body)

    def test_lawyer_pages_only_from_this_computer(self):
        r = self.client.get("/api/lawyer/cases", headers={"host": "example.com"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.get("/api/lawyer/cases/not-a-case").status_code, 404)
        self.assertEqual(self.client.get("/lawyer").status_code, 200)


if __name__ == "__main__":
    unittest.main()
