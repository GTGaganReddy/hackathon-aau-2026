"""Verify button endpoint: a mock that waits and answers until the real check (behind login) exists."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.store import Store


class VerifyMockTests(unittest.TestCase):
    def test_verify_mock_answers_for_known_session_only(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch("app.main.store", Store(Path(folder))), \
             patch("app.main.VERIFY_MOCK_SECONDS", 0):
            client = TestClient(app)
            sid = client.post("/api/sessions").json()["id"]
            response = client.post(f"/api/sessions/{sid}/verify")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "mock")
            self.assertIsNone(response.json()["verified"])
            self.assertEqual(client.post("/api/sessions/unknown/verify").status_code, 404)


if __name__ == "__main__":
    unittest.main()
