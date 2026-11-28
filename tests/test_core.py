"""Core checks: RIS fetch, clause-to-paragraph mapping, missing-parameter loop,
citation verification/refusal and partial updates.

Run:  .venv\\Scripts\\python.exe -m unittest discover -s tests -v
RIS tests need internet once; afterwards they run from data/ris_cache (offline).
"""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

import app.main as main
from app import evidence
from app.domain import apply_result, candidate_rules, check_rule, load_domain, load_state
from app.services import fetch_ris
from app.store import Store

DATE = "2026-11-27"
DEMO_CLAUSE = "Das Studio ist berechtigt, den Monatsbeitrag jederzeit nach eigenem Ermessen zu erhöhen."


def ris(law, paragraph, as_of=DATE):
    try:
        return asyncio.run(fetch_ris(law, paragraph, as_of))
    except ConnectionError as exc:
        raise unittest.SkipTest(f"RIS offline and not cached: {exc}")


class RisFetchTests(unittest.TestCase):
    def test_mrg_1(self):
        r = ris("MRG", "1")
        self.assertIn("/P1/", r["citation_url"])
        self.assertIn("Dieses Bundesgesetz gilt für die Miete von Wohnungen", r["text"])
        self.assertNotIn("Seite 1 von", r["text"])  # RIS page boilerplate stripped

    def test_kschg_6_and_6a_are_not_confused(self):
        six, six_a = ris("KSchG", "6"), ris("KSchG", "§ 6a")
        self.assertIn("/P6/", six["citation_url"])
        self.assertIn("Unzulässige Vertragsbestandteile", six["text"])
        self.assertIn("/P6a/", six_a["citation_url"])
        self.assertIn("Geldschuld", six_a["text"])

    def test_abgb_879_not_879a(self):
        r = ris("ABGB", "879")
        self.assertIn("/P879/", r["citation_url"])
        self.assertIn("gröblich benachteiligt", r["text"])

    def test_historic_version_differs(self):
        old, new = ris("KSchG", "6", "2024-03-01"), ris("KSchG", "6", "2026-02-01")
        self.assertNotEqual(old["citation_url"], new["citation_url"])  # different consolidated versions


class MappingTests(unittest.TestCase):
    def test_price_clause_maps_to_kschg_6_and_is_checked_against_ris(self):
        cfg = load_domain("consumer_contract")
        rules = {r["id"]: r for r in candidate_rules(cfg, [DEMO_CLAUSE])}
        self.assertIn("price_change_unilateral", rules)
        rule = rules["price_change_unilateral"]
        self.assertTrue(check_rule(rule, ris(rule["law"], rule["paragraph"])["text"]))
        self.assertFalse(check_rule(rule, ris("ABGB", "879")["text"]))  # negative control

    def test_every_configured_rule_matches_its_ris_text(self):
        cfg = load_domain("consumer_contract")
        for rule in cfg["clause_rules"]:
            with self.subTest(rule=rule["id"]):
                law = ris(rule["law"], rule["paragraph"])
                self.assertTrue(check_rule(rule, law["text"], law["segments"]))  # terms AND Abs./Z. verified


class PinpointAndWebTests(unittest.TestCase):
    def test_pinpoint_checked_against_ris_structure(self):
        from app.domain import check_pinpoint
        segs = ris("KSchG", "6")["segments"]
        z5 = "höheres als das bei der Vertragsschließung bestimmte Entgelt"
        self.assertTrue(check_pinpoint("Abs. 1 Z 5", z5, segs))
        self.assertFalse(check_pinpoint("Abs. 1 Z 4", z5, segs))   # quote is not in Z 4
        self.assertFalse(check_pinpoint("Abs. 7", "", segs))        # Abs. 7 does not exist
        self.assertTrue(check_pinpoint("Abs. 2 Z 7", "Schiedsrichter", segs))
        self.assertIsNone(check_pinpoint(None, z5, segs))

    def test_wrong_pinpoint_is_removed_from_label(self):
        from app.domain import verify_citations
        law = ris("KSchG", "6")
        ok, _ = verify_citations([{"id": "c1", "type": "ris", "law": "KSchG", "paragraph": "6", "pinpoint": "Abs. 3",
                                   "quote": "höheres als das bei der Vertragsschließung bestimmte Entgelt"}],
                                 [evidence.ris_record(law)], DATE)
        self.assertFalse(ok["c1"]["pinpoint_verified"])
        self.assertNotIn("Abs. 3", ok["c1"]["label"])

    def test_web_citation_needs_fetched_page_and_exact_quote(self):
        from app.domain import verify_citations
        ev = [{"type": "web", "url": "https://www.ktn.gv.at/info", "title": "Info", "text": "Veranstaltungen sind zu melden."}]
        ok, rejected = verify_citations([
            {"id": "w1", "type": "web", "url": "https://www.ktn.gv.at/info", "quote": "Veranstaltungen sind zu melden"},
            {"id": "w2", "type": "web", "url": "https://www.ktn.gv.at/info", "quote": "keine Meldung nötig"},
            {"id": "w3", "type": "web", "url": "https://www.ktn.gv.at/other", "quote": "x"}], ev, None)
        self.assertEqual(list(ok), ["w1"])
        self.assertEqual(ok["w1"]["attribution"], "Quelle: ktn.gv.at")
        self.assertEqual(len(rejected), 2)

    def test_web_allowlist(self):
        from app.services import fetch_official_page, host_allowed
        self.assertTrue(host_allowed("www.ktn.gv.at", ["ktn.gv.at"]))
        self.assertFalse(host_allowed("ktn.gv.at.evil.com", ["ktn.gv.at"]))
        for url in ["https://example.com/", "http://www.ktn.gv.at/"]:
            with self.assertRaises(ValueError):
                asyncio.run(fetch_official_page(url, ["ktn.gv.at"]))

    def test_draft_reply_is_short(self):
        from app.domain import short_reply
        long = ("I've rewritten your draft as a more formal agreement. It now has numbered clauses. It adds a deposit "
                "clause and a signature block. **Fill in** every bracket. Datenquelle: RIS.")
        out = short_reply(long, "en", True)
        self.assertEqual(out, "I've rewritten your draft as a more formal agreement. It now has numbered clauses.")
        self.assertEqual(short_reply("", "de", True), "Ich habe das Dokument rechts aktualisiert.")

    def test_one_question(self):
        from app.domain import one_question
        spec = load_domain("consumer_contract")["parameters"][2]
        self.assertEqual(one_question("Wann? Und als Privatperson?", spec, "de"), spec["question"]["de"])
        self.assertEqual(one_question("Wann wurde der Vertrag abgeschlossen?", spec, "de"), "Wann wurde der Vertrag abgeschlossen?")


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.patches = [patch.object(main, "DATA", self.root), patch.object(main, "store", self.store)]
        for p in self.patches:
            p.start()
        self.sid = self.store.create_session()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_missing_parameter_triggers_search_then_question(self):
        pdf = fitz.open()
        pdf.new_page().insert_text((72, 72), "Mitgliedsvertrag Fitnessstudio")
        self.store.add_file(self.sid, "vertrag.pdf", pdf.tobytes())
        calls = []

        async def runner(provider, store, sid, system, prompt, run_id):
            calls.append(json.loads(prompt)["engine_note"])
            if len(calls) == 2:  # second attempt: model searched, found nothing useful
                evidence.log(store.root, sid, run_id, {"type": "search", "query": "Vertragsdatum", "hits": 0})
            return json.dumps({"reply": "ok", "parameters": {"clause_text": {"value": DEMO_CLAUSE, "source": {"type": "input"}}},
                               "sections": {"summary": [{"type": "paragraph", "text": "guess", "cite": []}]}})

        r = asyncio.run(main.run_turn(self.sid, "Prüfe: " + DEMO_CLAUSE, "review", None, "fake", runner))
        self.assertEqual(len(calls), 2, "engine must retry with a search before asking")
        self.assertIn("search_chunks", calls[1])
        self.assertIn("contract_type", r["missing"])
        self.assertTrue(r["question"])
        self.assertNotIn("blocks", r)  # never drafts on missing facts
        self.assertEqual(load_state(self.root, self.sid)["params"]["clause_text"]["value"], DEMO_CLAUSE)

    def _filled_state(self):
        state = load_state(self.root, self.sid, "consumer_contract")
        for k, v in {"contract_type": "Fitnessstudio", "consumer_status": "ja", "contract_date": DATE,
                     "clause_text": DEMO_CLAUSE}.items():
            state["params"][k] = {"value": v, "source": {"type": "input"}}
        return state

    def test_unretrieved_citation_is_rejected_and_engine_refuses(self):
        cfg, state = load_domain("consumer_contract"), self._filled_state()
        payload = {"reply": "x", "citations": [{"id": "c1", "type": "ris", "law": "KSchG", "paragraph": "6", "quote": "irgendwas"}],
                   "sections": {"summary": [{"type": "paragraph", "text": "Nicht verbindlich.", "cite": ["c1"]}],
                                "assessment": [{"type": "paragraph", "text": "Ohne Quelle.", "cite": []}]}}
        r = apply_result(cfg, state, "review", payload, [], "Prüfe")
        self.assertTrue(r["refused"])
        self.assertEqual(r["rejected_citations"][0]["reason"], "RIS paragraph was never fetched in this session")
        self.assertEqual(len(r["dropped_claims"]), 2)

    def test_verified_citation_and_partial_update(self):
        cfg, state = load_domain("consumer_contract"), self._filled_state()
        law = ris("KSchG", "6")
        ev = [evidence.ris_record(law)]
        quote = "höheres als das bei der Vertragsschließung bestimmte Entgelt zusteht"
        cite = [{"id": "c1", "type": "ris", "law": "KSchG", "paragraph": "6", "pinpoint": "Abs. 1 Z 5", "quote": quote},
                {"id": "c2", "type": "ris", "law": "KSchG", "paragraph": "6", "quote": "not in the law text"}]
        sections = {"summary": [{"type": "paragraph", "text": "Nicht verbindlich.", "cite": ["c1"]}],
                    "clause": [{"type": "quote", "text": DEMO_CLAUSE}],
                    "assessment": [{"type": "paragraph", "text": "Z 5.", "cite": ["c1", "c2"]}],
                    "next_steps": [{"type": "paragraph", "text": "Schriftlich widersprechen."}]}
        r1 = apply_result(cfg, state, "review", {"reply": "ok", "citations": cite, "sections": sections}, ev, "Prüfe")
        self.assertFalse(r1.get("refused"))
        self.assertTrue(any(c["quote_verified"] and c["url"] == law["citation_url"] for c in r1["citations"]))
        self.assertTrue(any(not c["quote_verified"] and not c["quote"] for c in r1["citations"]))  # bad quote hidden
        self.assertTrue(all(c["attribution"].startswith("Datenquelle: RIS") for c in r1["citations"]))

        # user changes only the consumer status: 'clause' (depends on clause_text) must be kept
        changed = {k: [{"type": "paragraph", "text": "NEU " + k, "cite": ["c1"]}] for k in sections}
        r2 = apply_result(cfg, state, "review", {"reply": "ok", "citations": cite[:1], "sections": changed,
                          "parameters": {"consumer_status": {"value": "ja, privat", "source": {"type": "input"}}}}, ev, "Korrektur")
        self.assertEqual(r2["changed_parameters"], ["consumer_status"])
        self.assertIn("clause", r2["kept_sections"])
        self.assertEqual(state["draft"]["sections"]["clause"][0]["text"], DEMO_CLAUSE)
        self.assertTrue(state["draft"]["sections"]["next_steps"][0]["text"].startswith("NEU"))

    def test_learns_profile_facts_across_conversations(self):
        async def runner(provider, store, sid, system, prompt, run_id):
            return json.dumps({"reply": "ok", "parameters": {
                "consumer_status": {"value": "ja, Privatperson", "source": {"type": "input"}}}})

        r = asyncio.run(main.run_turn(self.sid, "Ich bin Privatperson.", "review", None, "fake", runner))
        self.assertEqual(r["learned"], ["consumer_status"])
        self.assertTrue((self.root / "profile.json").is_file())

        new_sid = self.store.create_session()  # a later, separate conversation

        async def runner2(provider, store, sid, system, prompt, run_id):
            known = json.loads(prompt)["known_parameters"]
            self.assertEqual(known["consumer_status"]["value"], "Private person (Verbraucher)")  # stored as a clean option
            self.assertEqual(known["consumer_status"]["source"]["type"], "profile")
            return json.dumps({"reply": "ok"})

        r2 = asyncio.run(main.run_turn(new_sid, "Neue Klausel prüfen", "review", None, "fake", runner2))
        self.assertNotIn("consumer_status", r2["missing"])  # not asked again

    def test_line_provenance_tags(self):
        from app.domain import merge_parameters
        cfg, state = load_domain("consumer_contract"), load_state(self.root, self.sid, "consumer_contract")
        asked = "Welches Entgelt wird vereinbart?"
        payload = {"parameters": {"price": {"value": "EUR 1.200 pro Monat", "source": {"type": "input"}},
                                  "parties": {"value": "Ich und AA GmbH", "source": {"type": "input"}}}}
        merge_parameters(cfg, state, payload, [], "1200 alles inklusive", asked)
        src = state["params"]["price"]["source"]
        self.assertEqual((src["type"], src["asked"], src["said"]), ("user", asked, "1200 alles inklusive"))

        # create mode: every block lists the facts it uses; unknown facts are dropped
        for k in ("contract_type", "consumer_status", "subject", "start_date"):
            state["params"][k] = {"value": "x" if k != "start_date" else "2026-12-01", "source": {"type": "input"}}
        sections = {"subject": [{"type": "paragraph", "text": "Miete: EUR 1.200.", "facts": ["price", "unknown"]}],
                    "parties": [{"type": "paragraph", "text": "Vermieter: AA GmbH.", "facts": ["parties"]}]}
        r = apply_result(cfg, state, "create", {"reply": "ok", "sections": sections}, [], "Erstelle den Vertrag")
        rent = next(b for b in r["blocks"] if b.get("text", "").startswith("Miete"))
        self.assertEqual([f["name"] for f in rent["facts"]], ["price"])
        self.assertEqual(rent["facts"][0]["source"]["asked"], asked)
        self.assertEqual(rent["cites"], [])

    def test_infer_personal_details_in_text(self):
        from app.domain import infer_facts
        cfg = load_domain("consumer_contract")
        params = {"counterparty": {"value": "AA GmbH"}, "price": {"value": "EUR 1,200 per month, all inclusive"},
                  "start_date": {"value": "2026-11-28"}, "parties": {"value": "Tenant: Max Muster; Landlord: AA GmbH"}}
        self.assertEqual(sorted(infer_facts(cfg, "The monthly rent is EUR 1.200,00.", params)), ["price"])
        self.assertEqual(infer_facts(cfg, "The tenancy commences on 28 November 2026.", params), ["start_date"])
        self.assertEqual(sorted(infer_facts(cfg, "Landlord: AA GmbH; Tenant: Max Muster", params)), ["counterparty", "parties"])
        self.assertEqual(infer_facts(cfg, "The Tenant shall use the Property with due care.", params), [])

    def test_second_domain_is_config_only(self):
        cfg = load_domain("event_permit_carinthia")
        state = load_state(self.root, self.sid, "event_permit_carinthia")
        r = apply_result(cfg, state, "review", {"reply": "x"}, [], "Wir planen ein Fest")
        self.assertEqual(r["missing"][0], "event_name")
        self.assertTrue(r["question"])


if __name__ == "__main__":
    unittest.main()
