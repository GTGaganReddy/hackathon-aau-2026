"""Credential settings never return secrets or accept cross-origin writes."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app


class SettingsTests(unittest.TestCase):
    def test_key_and_provider_controls(self):
        secrets = {}

        def get_password(service, name):
            return secrets.get(name)

        def set_password(service, name, value):
            secrets[name] = value

        def delete_password(service, name):
            secrets.pop(name)

        with tempfile.TemporaryDirectory() as folder, \
             patch("app.main.DATA", Path(folder)), \
             patch("app.providers.keyring.get_password", side_effect=get_password), \
             patch("app.providers.keyring.set_password", side_effect=set_password), \
             patch("app.providers.keyring.delete_password", side_effect=delete_password), \
             patch("app.providers.codex_status", return_value=True):
            client = TestClient(app)
            key = "sk-test-" + "a" * 40
            cross = client.put("/api/settings/keys/anthropic", json={"key": key}, headers={"Origin": "https://other.example"})
            self.assertEqual(cross.status_code, 403)
            saved = client.put("/api/settings/keys/anthropic", json={"key": key})
            self.assertEqual(saved.status_code, 200)
            self.assertTrue(saved.json()["anthropic_api_key"])
            self.assertNotIn(key, saved.text)
            choice = client.put("/api/settings/provider", json={"provider": "codex_account"})
            self.assertEqual(choice.json()["selected"], "codex_account")
            self.assertEqual(client.get("/api/health").json()["provider"], "codex_account")
            self.assertEqual(client.delete("/api/settings/keys/anthropic").status_code, 200)
            self.assertFalse(client.get("/api/settings/providers").json()["anthropic_stored_key"])


if __name__ == "__main__":
    unittest.main()
