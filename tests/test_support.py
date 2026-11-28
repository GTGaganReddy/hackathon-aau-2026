"""Support check: a correct quote that does not back the claim is removed; partial support is marked;
a failed check keeps the results and says so."""

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

import app.main as main
from app import evidence, support, workspace
from app.store import Store

LAW = ("Für den Verbraucher sind besonders solche Vertragsbestimmungen nicht verbindlich, nach denen dem Unternehmer "
       "auf sein Verlangen für seine Leistung ein höheres als das bei der Vertragsschließung bestimmte Entgelt zusteht.")


class SupportCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.patches = [patch.object(main, "DATA", self.root), patch.object(main, "store", self.store)]
        for p in self.patches:
            p.start()
        self.sid = self.store.create_session()
        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text((50, 72), "Vertrag abgeschlossen am 2024-03-01.", fontsize=9)
        page.insert_text((50, 92), "2. Das Studio darf den Monatsbeitrag jederzeit nach eigenem Ermessen erhöhen.", fontsize=9)
        page.insert_text((50, 112), "4. Streitigkeiten entscheidet ausschließlich ein Schiedsgericht.", fontsize=9)
        self.file = self.store.add_file(self.sid, "vertrag.pdf", pdf.tobytes())
        self.store.set_preference(self.sid, "consumer_status", "Private person (Verbraucher)", "test")

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(workspace.path(self.sid), ignore_errors=True)
        self.tmp.cleanup()

    async def agent(self, provider, store, sid, system, prompt, run_id):
        evidence.log(store.root, sid, run_id, {"type": "ris", "law": "KSchG", "paragraph": "6", "as_of": "2024-03-01",
                                               "url": "https://www.ris.bka.gv.at/x", "text": LAW, "segments": []})
        fid = self.file["id"]
        return json.dumps({
            "reply": "Done.",
            "parameters": {"contract_type": {"value": "Fitnessstudio", "source": {"type": "input"}},
                           "contract_date": {"value": "2024-03-01", "source": {"type": "file", "file_id": fid, "page": 1}}},
            "citations": [{"id": "c1", "type": "ris", "law": "KSchG", "paragraph": "6", "quote": "ein höheres als das bei der Vertragsschließung bestimmte Entgelt zusteht"}],
            "sections": {"summary": [{"type": "paragraph", "text": "Clause 2 is likely not binding.", "cite": ["c1"]},
                                     {"type": "paragraph", "text": "Clause 4 is void because of the price rule.", "cite": ["c1"]}]},
            "findings": [
                {"clause": "2", "title": "Price increase", "file_id": fid, "page": 1, "quote": "darf den Monatsbeitrag jederzeit nach eigenem Ermessen erhöhen",
                 "issue": "One-sided price increase.", "cite": ["c1"]},
                {"clause": "4", "title": "Arbitration", "file_id": fid, "page": 1, "quote": "Streitigkeiten entscheidet ausschließlich ein Schiedsgericht",
                 "issue": "Arbitration is not binding.", "cite": ["c1"]}]})

    def run_turn(self, checker):
        return asyncio.run(main.run_turn(self.sid, "review this", "review", None, "fake", self.agent, lang="en", checker=checker))

    def test_unsupported_removed_partial_marked(self):
        seen = {}

        async def checker(provider, system, prompt):
            seen["claims"] = json.loads(prompt)["claims"]
            return json.dumps({"results": [
                {"id": "f1", "verdict": "partial", "reason": "Only if no index clause exists."},
                {"id": "f2", "verdict": "unsupported", "reason": "The quote is about prices, not arbitration."},
                {"id": "s:summary:0", "verdict": "supports", "reason": "ok"},
                {"id": "s:summary:1", "verdict": "unsupported", "reason": "Price rule says nothing about clause 4."}]})

        r = self.run_turn(checker)
        ids = [c["id"] for c in seen["claims"]]
        self.assertEqual(ids, ["f1", "f2", "s:summary:0", "s:summary:1"])
        self.assertTrue(all(c["sources"][0]["quote"] for c in seen["claims"]))   # the judge sees the exact quotes
        self.assertEqual([f["clause"] for f in r["findings"]], ["2"])           # arbitration finding removed
        self.assertEqual(r["findings"][0]["support"], "partial")
        self.assertEqual(r["findings"][0]["n"], 1)
        texts = [b.get("text", "") for b in r["blocks"]]
        self.assertTrue(any("Clause 2 is likely not binding" in t for t in texts))
        self.assertFalse(any("Clause 4 is void" in t for t in texts))
        self.assertEqual(r["support_check"], {"checked": 4, "unsupported": 2, "partial": 1})
        self.assertTrue(any(d.get("reason", "").startswith("source does not support it") for d in r["dropped_findings"]))
        state = json.loads((self.root / self.sid / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(len(state["draft"]["findings"]), 1)                    # the saved draft agrees

    def test_everything_unsupported_means_refusal(self):
        async def checker(provider, system, prompt):
            return json.dumps({"results": [{"id": c["id"], "verdict": "unsupported", "reason": "no"} for c in json.loads(prompt)["claims"]]})
        r = self.run_turn(checker)
        self.assertTrue(r["refused"])
        self.assertEqual(r["findings"], [])

    def test_failed_check_keeps_results_and_says_so(self):
        async def checker(provider, system, prompt):
            raise RuntimeError("usage limit reached")
        r = self.run_turn(checker)
        self.assertEqual(len(r["findings"]), 2)
        self.assertIn("usage limit reached", r["support_check"]["error"])
        self.assertTrue(any("Support check did not run" in w for w in r["warnings"]))

    def test_checker_without_verdicts_is_an_error_not_a_pass(self):
        with self.assertRaises(ValueError):
            support.parse('{"results": []}', [{"id": "f1"}])


if __name__ == "__main__":
    unittest.main()
