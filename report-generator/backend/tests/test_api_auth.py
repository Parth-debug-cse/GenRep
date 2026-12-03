import importlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import auth
import document_library


class AuthenticatedAPITests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.patches = [
            patch.object(auth, "AUTH_DATABASE_PATH", root / "accounts.sqlite3"),
            patch.object(document_library, "KNOWLEDGE_DIR", root),
            patch.object(document_library, "DATABASE_PATH", root / "library.sqlite3"),
            patch.object(
                document_library,
                "_embed_texts",
                side_effect=lambda texts: [[1.0, 0.0] for _ in texts],
            ),
        ]
        for item in self.patches:
            item.start()
        self.main = importlib.import_module("main")
        self.client = TestClient(self.main.app)

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp_dir.cleanup()

    def _register(self, username):
        response = self.client.post(
            "/auth/register",
            json={"username": username, "password": "secure-example-password"},
        )
        self.assertEqual(response.status_code, 200)
        token = response.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}, response.json()["user_id"]

    def test_library_and_generation_require_authentication(self):
        self.assertEqual(self.client.get("/documents").status_code, 401)
        response = self.client.post(
            "/generate",
            json={"prompt": "Create a detailed course report on climate adaptation."},
        )
        self.assertEqual(response.status_code, 401)

    def test_document_access_and_job_routes_are_scoped_to_account(self):
        alice_headers, alice_id = self._register("alice")
        bob_headers, _ = self._register("bob")

        uploaded = self.client.post(
            "/documents",
            headers=alice_headers,
            files={"file": ("notes.txt", b"Private course notes about climate adaptation.")},
        )
        self.assertEqual(uploaded.status_code, 200)
        document_id = uploaded.json()["document"]["id"]
        self.assertEqual(
            len(self.client.get("/documents", headers=alice_headers).json()["documents"]),
            1,
        )
        self.assertEqual(
            self.client.get("/documents", headers=bob_headers).json()["documents"], []
        )
        self.assertEqual(
            self.client.delete(
                f"/documents/{document_id}", headers=bob_headers
            ).status_code,
            404,
        )

        job_id = "alice-owned-job"
        self.main.job_store[job_id] = ("celery-task-id", time.time(), alice_id)
        try:
            self.assertEqual(
                self.client.get(f"/status/{job_id}", headers=bob_headers).status_code,
                404,
            )
            self.assertEqual(
                self.client.get(f"/download/{job_id}", headers=bob_headers).status_code,
                404,
            )
        finally:
            self.main.job_store.pop(job_id, None)


if __name__ == "__main__":
    unittest.main()
