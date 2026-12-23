from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from musify.accounts import AccountManager, hash_password, verify_password_hash
from musify.auth import SessionManager


class AccountPasswordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)

    def test_password_is_hashed_and_hidden_from_public_view(self) -> None:
        manager = AccountManager(self.data_dir)
        account = manager.create("Mia", "secret123")
        self.assertTrue(account["hasPassword"])
        self.assertNotIn("passwordHash", account)
        self.assertTrue(manager.has_password(account["id"]))
        self.assertTrue(manager.verify_password(account["id"], "secret123"))
        self.assertFalse(manager.verify_password(account["id"], "wrong"))
        stored = json.loads((self.data_dir / "accounts" / "accounts.json").read_text(encoding="utf-8"))
        raw_account = next(a for a in stored["accounts"] if a["id"] == account["id"])
        self.assertNotIn("secret123", json.dumps(raw_account))
        self.assertTrue(raw_account["passwordHash"].startswith("pbkdf2_sha256$"))

        # Reload keeps the password and still hides the hash.
        again = AccountManager(self.data_dir)
        self.assertTrue(again.verify_password(account["id"], "secret123"))
        self.assertNotIn("passwordHash", again.get(account["id"]))
        self.assertTrue(again.get(account["id"])["hasPassword"])

    def test_password_change_and_validation(self) -> None:
        manager = AccountManager(self.data_dir)
        account = manager.create("Mia", "secret123")
        with self.assertRaises(ValueError):
            manager.create("TooShort", "abc")
        with self.assertRaises(ValueError):
            manager.set_password(account["id"], "")
        updated = manager.set_password(account["id"], "newsecret")
        self.assertTrue(updated["hasPassword"])
        self.assertFalse(manager.verify_password(account["id"], "secret123"))
        self.assertTrue(manager.verify_password(account["id"], "newsecret"))
        self.assertTrue(verify_password_hash("newsecret", manager._accounts[account["id"]]["passwordHash"]))
        self.assertFalse(verify_password_hash("newsecret", "not-a-hash"))
        self.assertIn("pbkdf2_sha256$", hash_password("another"))

    def test_legacy_account_without_password(self) -> None:
        manager = AccountManager(self.data_dir)
        account = manager.create("Open")
        self.assertFalse(account["hasPassword"])
        self.assertFalse(manager.has_password(account["id"]))
        self.assertFalse(manager.verify_password(account["id"], ""))
        locked = manager.set_password(account["id"], "lock1234")
        self.assertTrue(locked["hasPassword"])
        self.assertTrue(manager.verify_password(account["id"], "lock1234"))

    def test_find_by_name_is_case_insensitive(self) -> None:
        manager = AccountManager(self.data_dir)
        account = manager.create("Mia Rose")
        self.assertEqual(manager.find("  mia rose ")["id"], account["id"])
        self.assertEqual(manager.find(account["id"])["id"], account["id"])
        self.assertIsNone(manager.find("nobody"))


class SessionManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)
        self.accounts = AccountManager(self.data_dir)
        self.mia = self.accounts.create("Mia", "secret123")

    def test_multiple_sessions_share_account_and_survive_restart(self) -> None:
        sessions = SessionManager(self.accounts)
        desktop = sessions.create(self.mia["id"])
        mobile = sessions.create(self.mia["id"])
        self.assertNotEqual(desktop, mobile)
        self.assertEqual(sessions.resolve(desktop)["accountId"], self.mia["id"])
        self.assertEqual(sessions.resolve(mobile)["accountId"], self.mia["id"])
        self.assertEqual(sessions.count_for_account(self.mia["id"]), 2)

        # Session tokens are not stored in clear text on disk.
        raw = (self.data_dir / "sessions.json").read_text(encoding="utf-8")
        self.assertNotIn(desktop, raw)
        self.assertNotIn(mobile, raw)

        again = SessionManager(self.accounts)
        self.assertEqual(again.resolve(desktop)["accountId"], self.mia["id"])
        self.assertEqual(again.resolve(mobile)["accountId"], self.mia["id"])

    def test_logout_one_device_keeps_other_signed_in(self) -> None:
        sessions = SessionManager(self.accounts)
        desktop = sessions.create(self.mia["id"])
        mobile = sessions.create(self.mia["id"])
        self.assertTrue(sessions.delete(desktop))
        self.assertIsNone(sessions.resolve(desktop))
        self.assertEqual(sessions.resolve(mobile)["accountId"], self.mia["id"])
        self.assertFalse(sessions.delete(desktop))
        self.assertIsNone(sessions.resolve("bogus-token"))

    def test_delete_for_account_and_prune_deleted_accounts(self) -> None:
        sessions = SessionManager(self.accounts)
        other = self.accounts.create("Leo", "secret123")
        mia_token = sessions.create(self.mia["id"])
        other_token = sessions.create(other["id"])
        self.assertEqual(sessions.delete_for_account(other["id"]), 1)
        self.assertIsNone(sessions.resolve(other_token))
        self.assertEqual(sessions.resolve(mia_token)["accountId"], self.mia["id"])
        self.accounts.delete(other["id"])
        self.assertEqual(sessions.delete_for_account(other["id"]), 0)

    def test_expired_session_is_rejected(self) -> None:
        sessions = SessionManager(self.accounts)
        token = sessions.create(self.mia["id"])
        path = self.data_dir / "sessions.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        for entry in raw["sessions"].values():
            entry["expiresAt"] = "2000-01-01T00:00:00Z"
        path.write_text(json.dumps(raw), encoding="utf-8")
        reloaded = SessionManager(self.accounts)
        self.assertIsNone(reloaded.resolve(token))
        self.assertEqual(reloaded._sessions, {})

    def test_missing_account_rejected(self) -> None:
        sessions = SessionManager(self.accounts)
        with self.assertRaises(KeyError):
            sessions.create("acc-missing")


if __name__ == "__main__":
    unittest.main()
