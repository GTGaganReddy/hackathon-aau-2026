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
from app.domain import load_domain, load_state, merge_parameters, missing, normalize_option, verify_citations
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
        self.assertTrue((root / "skills" / "review-whole-contract" / "SKILL.md").is_file())
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("skills/review-whole-contract/SKILL.md", readme)
        self.assertIn("skills/evidence-grounding/SKILL.md", readme)          # shared harness skill
        self.assertIn("knowledge/notes/kschg-6-abs1-vs-abs2.md", readme)
        self.assertTrue((root / "knowledge" / "notes" / "kschg-6-abs1-vs-abs2.md").is_file())
        self.assertIn("parameters", json.loads((root / "domain.json").read_text(encoding="utf-8")))
        self.assertFalse(str(root).startswith(str(main.ROOT)), "workspace must live outside the repo")

    def test_harness_skills_index_and_override(self):
        from app.workspace import frontmatter, skill_list
        meta, body = frontmatter("---\nname: x\ndescription: Use when y.\n---\n# Body\n")
        self.assertEqual((meta["name"], meta["description"], body.strip()), ("x", "Use when y.", "# Body"))
        self.assertEqual(frontmatter("# no meta")[0], {})
        skills = {s["name"]: s for s in skill_list("consumer_contract")}
        self.assertEqual(skills["evidence-grounding"]["scope"], "shared")
        self.assertEqual(skills["review-whole-contract"]["scope"], "domain")
        self.assertTrue(all(s["description"].startswith("Use ") for s in skills.values()))  # tells the agent when to open it
        self.assertIn("evidence-grounding", {s["name"] for s in skill_list("event_permit_carinthia")})  # every domain gets it

    def test_law_library_picks_the_version_for_the_contract_date(self):
        from app.workspace import law_library
        cache = self.root / "ris_cache"
        cache.mkdir()
        for d in ("2020-01-01", "2024-03-01", "2026-11-28"):
            (cache / f"KSchG_6_{d}.json").write_text(json.dumps({"law": "KSchG", "as_of": d, "text": d, "segments": [
                {"abs": "1", "z": "5", "text": f"version {d}"}]}), encoding="utf-8")
        (cache / "StGB_1_2024-03-01.json").write_text("{}", encoding="utf-8")   # not an allowed law
        lib = law_library(cache, ["KSchG", "ABGB"], "2025-06-30")
        self.assertEqual([(e["law"], e["paragraph"], e["data"]["as_of"]) for e in lib], [("KSchG", "6", "2024-03-01")])
        self.assertEqual(law_library(cache, ["KSchG"], "2010-01-01")[0]["data"]["as_of"], "2020-01-01")  # earliest after
        cfg, state = load_domain("consumer_contract"), load_state(self.root, self.sid, "consumer_contract")
        state["params"]["contract_date"] = {"value": "2025-06-30", "source": {"type": "input"}}
        root = workspace.build(self.store, self.sid, cfg, state, [])
        law = (root / "knowledge" / "law" / "KSchG-6.md").read_text(encoding="utf-8")
        self.assertIn("Z 5: version 2024-03-01", law)
        self.assertIn('fetch_ris("KSchG", "6", "2025-06-30")', law)   # how to cite it for the contract date
        self.assertIn("KSchG-6.md", (root / "knowledge" / "law" / "INDEX.md").read_text(encoding="utf-8"))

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

    def test_profile_status_is_a_clean_option_not_contract_text(self):
        from app.domain import prefill_from_profile
        cfg = load_domain("consumer_contract")
        spec = next(p for p in cfg["parameters"] if p["name"] == "consumer_status")
        self.assertEqual(normalize_option(spec, "Verbraucher (Privatperson) gegenüber Unternehmer (Fitnessstudio)"),
                         "Private person (Verbraucher)")
        self.assertEqual(normalize_option(spec, "nein, als Firma"), "Business (Unternehmer)")
        self.assertIsNone(normalize_option(spec, "maybe"))
        # an old free-text profile entry from a gym chat prefills a clean value in a new chat
        state = load_state(self.root, self.sid, "consumer_contract")
        prefill_from_profile(cfg, state, [{"name": "consumer_status",
                                           "value": "Verbraucher (Privatperson) gegenüber Unternehmer (Fitnessstudio)"}])
        self.assertEqual(state["params"]["consumer_status"]["value"], "Private person (Verbraucher)")
        self.assertNotIn("consumer_status", missing(cfg, state, "review"))

    def test_reply_keeps_the_question_and_whole_sentences(self):
        from app.domain import short_reply
        reply = ("I reviewed your software development agreement with AlpenByte Software GmbH against the consumer "
                 "protection rules in the KSchG and ABGB, and flagged 21 clauses that are probably not binding on you. "
                 "Your profile says you are a consumer, but it names a fitness studio as the other side. "
                 "Is this contract also one you signed as a private person?")
        out = short_reply(reply, "en", False)
        self.assertTrue(out.endswith("Is this contract also one you signed as a private person?"))
        self.assertNotIn("…", out)

    def test_findings_need_exact_wording_and_verified_law(self):
        from app.domain import apply_result
        cfg, state = load_domain("consumer_contract"), load_state(self.root, self.sid, "consumer_contract")
        for k, v in {"contract_type": "Fitnessstudio", "consumer_status": "Private person (Verbraucher)",
                     "contract_date": "2024-03-01"}.items():
            state["params"][k] = {"value": v, "source": {"type": "input"}}
        state["has_files"] = True
        law_text = "Für den Verbraucher sind besonders solche Vertragsbestimmungen nicht verbindlich, nach denen ein höheres Entgelt zusteht"
        ev = workspace.upload_evidence(self.store, self.sid) + [{
            "type": "ris", "law": "KSchG", "paragraph": "6", "as_of": "2024-03-01", "url": "https://www.ris.bka.gv.at/x",
            "text": law_text, "segments": []}]
        fid = self.file["id"]
        payload = {
            "citations": [{"id": "c1", "type": "ris", "law": "KSchG", "paragraph": "6", "quote": "ein höheres Entgelt zusteht"}],
            "sections": {"summary": [{"type": "paragraph", "text": "Problematisch.", "cite": ["c1"]}]},
            "findings": [
                {"clause": "2", "title": "Price", "file_id": fid, "page": 2, "quote": "den Monatsbeitrag jederzeit nach eigenem Ermessen", "issue": "x", "cite": ["c1"]},
                {"clause": "9", "title": "Invented", "file_id": fid, "page": 2, "quote": "this sentence is not in the contract", "issue": "x", "cite": ["c1"]},
                {"clause": "2b", "title": "No law", "file_id": fid, "page": 2, "quote": "Das Studio ist berechtigt", "issue": "x", "cite": []},
            ]}
        r = apply_result(cfg, state, "review", payload, ev, "Bitte prüfen", lang="de")
        self.assertEqual([f["clause"] for f in r["findings"]], ["2"])
        f = r["findings"][0]
        page = workspace.upload_evidence(self.store, self.sid)[1]["text"]
        self.assertEqual(page[f["start"]:f["end"]], f["quote"])
        self.assertEqual(f["n"], 1)
        self.assertTrue(all(c in {x["id"] for x in r["citations"]} for c in f["cite"]))
        self.assertEqual({d["reason"] for d in r["dropped_findings"]},
                         {"clause wording not found verbatim on that page", "no verified law citation"})
        # a follow-up turn without findings keeps the earlier ones
        r2 = apply_result(cfg, state, "review", {"sections": {}}, ev, "Danke", lang="de")
        self.assertEqual(len(r2["findings"]), 1)

        # selected clause: only that clause may change; report sections and findings from the model are ignored
        report_before = json.dumps(state["draft"]["sections"])
        sel = state["draft"]["findings"][0]
        r3 = apply_result(cfg, state, "review", {
            "reply": "Ich habe die Klausel fair formuliert.",
            "sections": {"summary": [{"type": "paragraph", "text": "ALLES NEU", "cite": ["c1"]}]},
            "findings": [],
            "revisions": [{"n": 1, "text": "Der Monatsbeitrag kann nur nach § 6 KSchG angepasst werden.", "note": "fair", "cite": ["c1"]},
                          {"n": 7, "text": "other clause"}]},
            ev, "Bitte ändern", lang="de", selected=sel)
        self.assertEqual(json.dumps(state["draft"]["sections"]), report_before)
        self.assertEqual(r3["revised_findings"], [1])
        self.assertEqual(r3["findings"][0]["revision"]["text"], "Der Monatsbeitrag kann nur nach § 6 KSchG angepasst werden.")
        self.assertEqual(r3["findings"][0]["quote"], sel["quote"])  # the original wording stays for the redline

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
