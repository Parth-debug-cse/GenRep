import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import auth


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.patch = patch.object(
            auth, "AUTH_DATABASE_PATH", Path(self.temp_dir.name) / "accounts.sqlite3"
        )
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temp_dir.cleanup()

    def test_registration_login_and_revocation(self):
        registration = auth.register("professor", "a-long-example-password")
        account = auth.authenticate(registration["access_token"])
        self.assertEqual(account["username"], "professor")

        login = auth.login("professor", "a-long-example-password")
        self.assertEqual(auth.authenticate(login["access_token"])["id"], account["id"])
        self.assertIsNone(auth.login("professor", "incorrect-password"))

        auth.revoke(registration["access_token"])
        self.assertIsNone(auth.authenticate(registration["access_token"]))

    def test_registration_rejects_weak_password_and_duplicate_username(self):
        with self.assertRaisesRegex(ValueError, "12 and 1024"):
            auth.register("professor", "short")
        auth.register("professor", "a-long-example-password")
        with self.assertRaisesRegex(ValueError, "already registered"):
            auth.register("PROFESSOR", "another-long-password")


if __name__ == "__main__":
    unittest.main()
