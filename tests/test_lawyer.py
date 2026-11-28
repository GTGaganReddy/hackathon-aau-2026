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

    def test_lawyer_pages_only_from_this_computer(self):
        r = self.client.get("/api/lawyer/cases", headers={"host": "example.com"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.get("/api/lawyer/cases/not-a-case").status_code, 404)
        self.assertEqual(self.client.get("/lawyer").status_code, 200)


if __name__ == "__main__":
    unittest.main()
