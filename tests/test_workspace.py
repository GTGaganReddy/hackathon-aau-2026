"""Agent workspace: the folder the agent explores, whole-document review without a pasted clause,
file citations checked against the upload itself, agent-proposed parameters, stream-json parsing."""

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

import app.main as main
from app import evidence, workspace
from app.domain import load_domain, load_state, merge_parameters, missing, verify_citations
from app.runners import _read_stream
from app.store import Store

PAGE2 = "Das Studio ist berechtigt, den Monatsbeitrag jederzeit nach eigenem Ermessen zu erhöhen."


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.patches = [patch.object(main, "DATA", self.root), patch.object(main, "store", self.store)]
        for p in self.patches:
            p.start()
        self.sid = self.store.create_session()
        pdf = fitz.open()
        pdf.new_page().insert_text((72, 72), "Mitgliedsvertrag Fitnessstudio, abgeschlossen am 2024-03-01")
        pdf.new_page().insert_text((72, 72), PAGE2, fontsize=9)
        self.file = self.store.add_file(self.sid, "vertrag.pdf", pdf.tobytes())

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(workspace.path(self.sid), ignore_errors=True)
        self.tmp.cleanup()

    def test_build_contains_pages_skills_and_schema(self):
        cfg, state = load_domain("consumer_contract"), load_state(self.root, self.sid, "consumer_contract")
        root = workspace.build(self.store, self.sid, cfg, state, [])
        fid = self.file["id"]
        folder = next((root / "uploads").glob(f"{fid}__*"))
        self.assertIn("erhöhen", (folder / "page-002.txt").read_text(encoding="utf-8"))
        self.assertIn(fid, (root / "uploads" / "INDEX.md").read_text(encoding="utf-8"))
        self.assertTrue((root / "skills" / "review-whole-contract.md").is_file())
        self.assertIn("skills/review-whole-contract.md", (root / "README.md").read_text(encoding="utf-8"))
        self.assertIn("parameters", json.loads((root / "domain.json").read_text(encoding="utf-8")))
        self.assertFalse(str(root).startswith(str(main.ROOT)), "workspace must live outside the repo")

    def test_uploaded_contract_replaces_pasted_clause(self):
        cfg, state = load_domain("consumer_contract"), load_state(self.root, self.sid, "consumer_contract")
        self.assertIn("clause_text", missing(cfg, state, "review"))
        state["has_files"] = True
        self.assertNotIn("clause_text", missing(cfg, state, "review"))

    def test_file_citation_checked_against_upload_without_tool_call(self):
        ev = workspace.upload_evidence(self.store, self.sid)
        fid = self.file["id"]
        ok, rejected = verify_citations([
            {"id": "c1", "type": "file", "file_id": fid, "page": 2, "quote": "nach eigenem Ermessen"},
            {"id": "c2", "type": "file", "file_id": fid, "page": 1, "quote": "nach eigenem Ermessen"},   # wrong page
            {"id": "c3", "type": "file", "file_id": fid, "page": 9, "quote": "nach eigenem Ermessen"},   # no such page
        ], ev, None)
        self.assertTrue(ok["c1"]["quote_verified"])
        self.assertFalse(ok["c2"]["quote_verified"])
        self.assertEqual(ok["c2"]["quote"], "")
        self.assertEqual(rejected[0]["id"], "c3")

    def test_agent_proposed_parameter(self):
        cfg, state = load_domain("consumer_contract"), load_state(self.root, self.sid, "consumer_contract")
        ev = workspace.upload_evidence(self.store, self.sid)
        fid = self.file["id"]
        payload = {"proposed_parameters": [
            {"name": "Price clause", "label": "Price clause", "value": "nach eigenem Ermessen", "why": "one-sided",
             "source": {"type": "file", "file_id": fid, "page": 2}},
            {"name": "invented", "value": "not in the document", "source": {"type": "file", "file_id": fid, "page": 2}},
            {"name": "contract_type", "value": "override attempt", "source": {"type": "input"}},
        ]}
        changed, warnings = merge_parameters(cfg, state, payload, ev, "x")
        self.assertTrue(state["params"]["price_clause"]["proposed"])
        self.assertNotIn("invented", state["params"])
        self.assertNotIn("contract_type", state["params"])
        self.assertEqual(changed, [], "proposed parameters never trigger section updates")
        self.assertTrue(any("invented" in w for w in warnings))

    def test_run_turn_builds_workspace_and_reviews_whole_document(self):
        seen = {}

        async def runner(provider, store, sid, system, prompt, run_id):
            seen["readme"] = (workspace.path(sid) / "README.md").is_file()
            seen["system"] = system
            evidence.log(store.root, sid, run_id, {"type": "workspace", "tool": "Read", "target": "uploads/x/page-001.txt"})
            return json.dumps({"reply": "ok", "question": "Sind Sie Privatperson?",
                               "parameters": {"contract_type": {"value": "Fitnessstudio", "source": {"type": "input"}}}})

        r = asyncio.run(main.run_turn(self.sid, "Bitte prüfe den Vertrag.", "review", None, "fake", runner))
        self.assertTrue(seen["readme"])
        self.assertIn("WHOLE-DOCUMENT REVIEW", seen["system"])
        self.assertNotIn("clause_text", r["missing"])
        self.assertIn({"type": "workspace", "tool": "Read", "target": "uploads/x/page-001.txt"}, r["steps"])

    def test_stream_json_parsing(self):
        lines = [
            {"type": "system", "subtype": "init"},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Grep", "input": {"pattern": "Kündigung"}},
                {"type": "tool_use", "name": "mcp__contract_workspace__fetch_ris", "input": {"law": "KSchG"}}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "{\"reply\": \"ok\"}"},
        ]
        final = _read_stream("\n".join(json.dumps(x) for x in lines), self.store, self.sid, "r1")
        self.assertEqual(final["result"], "{\"reply\": \"ok\"}")
        logged = evidence.read(self.root, self.sid, "r1")
        self.assertEqual(logged, [{"run_id": "r1", "type": "workspace", "tool": "Grep", "target": "Kündigung"}])


if __name__ == "__main__":
    unittest.main()
