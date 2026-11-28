import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
from fastapi.testclient import TestClient

from app.main import app
from app.store import Store


class WorkspaceSmokeTests(unittest.TestCase):
    def test_upload_search_and_page_window(self):
        import app.main as main

        class EmptyLibrary:  # the session's own search is under test, not the shared document library
            def search(self, *args, **kwargs):
                return []

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(main, "DATA", Path(tmp.name)), patch.object(main, "store", Store(Path(tmp.name))),
                  patch.object(main, "RagIndex", EmptyLibrary)):
            p.start()
            self.addCleanup(p.stop)
        client = TestClient(app)
        sid = client.post("/api/sessions").json()["id"]
        pdf = fitz.open()
        for number in range(1, 8):
            pdf.new_page().insert_text((72, 72), f"Page {number} price adjustment clause")
        response = client.post(f"/api/sessions/{sid}/files", files={"file": ("sample.pdf", pdf.tobytes())})
        self.assertEqual(response.status_code, 200)
        fid = response.json()["id"]
        first = client.post(f"/api/sessions/{sid}/search", json={"query": "price adjustment"}).json()["results"]
        second = client.post(f"/api/sessions/{sid}/search", json={"query": "price adjustment", "offset": 5}).json()["results"]
        self.assertEqual(len(first), 5)
        self.assertEqual(len(second), 2)
        self.assertEqual(len({x["id"] for x in first + second}), 7)
        window = client.get(f"/api/sessions/{sid}/files/{fid}/window?page=4&radius=2").json()
        self.assertEqual([p["page"] for p in window["pages"]], [2, 3, 4, 5, 6])

    def test_tool_server_config_is_shared(self):
        from app.runners import tool_server
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            sid = store.create_session()
            server = tool_server(store, sid, "run1")
            self.assertTrue(server["args"][0].endswith("codex_tools.py"))
            self.assertEqual(server["args"][1:], [sid, str(store.root), "run1"])


if __name__ == "__main__":
    unittest.main()
