"""Library RAG: chunking with page/section metadata, Qdrant + FTS5 hybrid search (RRF),
page windows that widen 5 -> 10 -> 20. Uses a deterministic stand-in embedder (no network);
the real embedder calls text-embedding-3-large with OPENAI_API_KEY."""

import hashlib
import math
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

from app.rag.index import RagIndex, WindowTracker, next_radius

NEEDLE = "Die Kaution beträgt höchstens drei Monatsmieten und ist binnen 14 Tagen zurückzuzahlen."


def fake_embed(self, texts):
    """Bag-of-words hashing vectors: similar wording -> similar vectors."""
    out = []
    for text in texts:
        v = [0.0] * 256
        for w in re.findall(r"\w+", text.casefold()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append([x / n for x in v])
    return out


def make_pdf(path: Path, pages: int = 60) -> None:
    pdf = fitz.open()
    for n in range(1, pages + 1):
        page = pdf.new_page()
        if n % 10 == 1:
            page.insert_text((72, 72), f"{n // 10 + 1}. Abschnitt {n // 10 + 1}", fontsize=18)
        body = NEEDLE if n == 40 else f"Allgemeine Bestimmungen zur Nutzung, Seite {n}. Es gelten die üblichen Regeln."
        page.insert_textbox(fitz.Rect(72, 110, 520, 400), body, fontsize=10)
    pdf.save(path)


class LibraryRagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patch = patch.object(RagIndex, "embed", fake_embed)
        self.patch.start()
        self.rag = RagIndex(self.root / "rag")
        self.pdf = self.root / "Hausordnung_gross.pdf"
        make_pdf(self.pdf)

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_ingest_search_window(self):
        r = self.rag.ingest(self.pdf, title="Hausordnung")
        self.assertEqual(r["status"], "indexed")
        self.assertEqual(r["page_count"], 60)
        self.assertGreater(r["chunk_count"], 3)
        self.assertEqual(self.rag.ingest(self.pdf)["status"], "already_indexed")  # sha256 dedupe

        hits = self.rag.search("Wie hoch ist die Kaution und wann wird sie zurückgezahlt?", top_k=5)
        self.assertTrue(hits)
        top = hits[0]
        self.assertIn(40, top["pages"])                      # metadata covers the right page
        self.assertEqual(top["page_number"], 40)             # and the window centre is the matching page
        self.assertIn("Kaution", top["text"])
        self.assertEqual(top["source_store"], "library")
        self.assertIn("lexical", top["retrieval_channels"])
        self.assertIn("semantic", top["retrieval_channels"])
        self.assertTrue(top["section"])                     # section path from the chunker

        w = self.rag.window(top["file_id"], 40, 5)
        self.assertEqual((w["start_page"], w["end_page"]), (35, 45))
        self.assertTrue(any(NEEDLE[:30] in p["text"] for p in w["pages"]))
        w = self.rag.window(top["file_id"], 58, 5)
        self.assertEqual((w["start_page"], w["end_page"]), (53, 60))  # clipped at the end

    def test_delete(self):
        r = self.rag.ingest(self.pdf)
        self.rag.delete(r["file_id"])
        self.assertEqual(self.rag.documents(), [])
        self.assertEqual(self.rag.search("Kaution"), [])

    def test_window_widens_on_repeated_reads(self):
        self.assertEqual([next_radius(None), next_radius(5), next_radius(10), next_radius(20)], [5, 10, 20, 20])
        t = WindowTracker()
        self.assertEqual(t.radius_for("f", 10), 5)
        self.assertEqual(t.radius_for("f", 12), 10)   # same area again -> wider
        self.assertEqual(t.radius_for("f", 10), 20)
        self.assertEqual(t.radius_for("f", 50), 5)    # different area -> fresh window
        self.assertEqual(t.radius_for("g", 10), 5)    # different file
        self.assertEqual(t.radius_for("f", 50, 2), 2)  # explicit override

    def test_rrf_matches_bubble_formula(self):
        sem = [{"id": "a", "text": "x"}, {"id": "b", "text": "y"}]
        lex = [{"id": "b", "text": "y"}, {"id": "c", "text": "z"}]
        fused = RagIndex.fuse(sem, lex, k=60)
        self.assertEqual(fused[0]["id"], "b")  # in both lists: 1/62 + 1/61
        self.assertAlmostEqual(fused[0]["rrf_score"], round(1 / 62 + 1 / 61, 5))
        self.assertEqual(fused[0]["retrieval_channels"], ["lexical", "semantic"])


if __name__ == "__main__":
    unittest.main()
