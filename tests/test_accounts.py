from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from musify.accounts import (
    ACCOUNT_ID_RE, DEFAULT_ACCOUNT_ID, DEFAULT_ACCOUNT_NAME, MAX_ACCOUNTS, AccountManager,
)
from musify.store import LibraryStore


def sample_track(n: int = 1) -> dict:
    return {"id": f"vid{n:08d}", "title": f"Song {n}", "artist": "Daft Punk", "duration": 200}


class AccountManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)

    def test_first_run_creates_default_profile_and_migrates_legacy_state(self) -> None:
        legacy = LibraryStore(self.data_dir / "state.json")
        legacy.toggle_like(sample_track(1))
        legacy.save_player({"tracks": [sample_track(2)], "index": 0, "volume": 0.5})
        self.assertTrue((self.data_dir / "state.json").exists())

        manager = AccountManager(self.data_dir)
        self.assertEqual(manager.default_id(), DEFAULT_ACCOUNT_ID)
        self.assertEqual(manager.list_accounts()[0]["name"], DEFAULT_ACCOUNT_NAME)
        self.assertTrue((self.data_dir / "accounts" / "accounts.json").exists())
        self.assertFalse((self.data_dir / "state.json").exists())
        self.assertTrue((self.data_dir / "accounts" / "default" / "state.json").exists())

        store = manager.store_for(DEFAULT_ACCOUNT_ID)
        self.assertEqual([t["id"] for t in store.snapshot()["liked"]], [sample_track(1)["id"]])
        saved = store.get_player()
        self.assertEqual(saved["tracks"][0]["id"], sample_track(2)["id"])
        self.assertEqual(saved["volume"], 0.5)

        # Opening again keeps the same profiles and data.
        again = AccountManager(self.data_dir)
        self.assertEqual(len(again.list_accounts()), 1)
        self.assertEqual([t["id"] for t in again.store_for("default").snapshot()["liked"]], [sample_track(1)["id"]])

    def test_existing_index_does_not_reimport_legacy_file(self) -> None:
        first = AccountManager(self.data_dir)
        first.create("Mia")
        # A stray legacy-state file written after setup must not overwrite profiles.
        (self.data_dir / "state.json").write_text('{"liked": []}', encoding="utf-8")
        second = AccountManager(self.data_dir)
        self.assertEqual([a["name"] for a in second.list_accounts()], ["You", "Mia"])
        self.assertTrue((self.data_dir / "state.json").exists())
        self.assertFalse((self.data_dir / "accounts" / "default" / "state.json").exists())

    def test_create_list_rename_delete(self) -> None:
        manager = AccountManager(self.data_dir)
        mia = manager.create("  Mia   Rose  ")
        self.assertEqual(mia["name"], "Mia Rose")
        self.assertTrue(ACCOUNT_ID_RE.fullmatch(mia["id"]))
        self.assertTrue(mia["id"].startswith("acc-"))
        self.assertTrue((self.data_dir / "accounts" / mia["id"]).is_dir())
        self.assertEqual([a["name"] for a in manager.list_accounts()], ["You", "Mia Rose"])

        with self.assertRaises(ValueError):
            manager.create("mia rose")  # names are unique, ignoring case
        with self.assertRaises(ValueError):
            manager.create("   ")
        with self.assertRaises(ValueError):
            manager.create("x" * 41)

        renamed = manager.rename(mia["id"], "Mia")
        self.assertEqual(renamed["name"], "Mia")
        self.assertEqual(manager.get(mia["id"])["name"], "Mia")
        with self.assertRaises(ValueError):
            manager.rename(mia["id"], "you")
        with self.assertRaises(KeyError):
            manager.rename("acc-missing", "Someone")
        with self.assertRaises(KeyError):
            manager.get("acc-missing")

        # Profiles stay separate in storage.
        manager.store_for(mia["id"]).toggle_like(sample_track(1))
        self.assertEqual(manager.store_for(mia["id"]).snapshot()["liked"][0]["id"], sample_track(1)["id"])
        self.assertEqual(manager.store_for("default").snapshot()["liked"], [])

        manager.delete(mia["id"])
        self.assertFalse(manager.exists(mia["id"]))
        self.assertFalse((self.data_dir / "accounts" / mia["id"]).exists())
        self.assertEqual([a["name"] for a in manager.list_accounts()], ["You"])
        with self.assertRaises(KeyError):
            manager.delete(mia["id"])

    def test_cannot_delete_last_profile(self) -> None:
        manager = AccountManager(self.data_dir)
        with self.assertRaises(ValueError):
            manager.delete("default")
        self.assertEqual(len(manager.list_accounts()), 1)

        second = manager.create("Mia")
        manager.delete("default")
        self.assertEqual(manager.default_id(), second["id"])
        with self.assertRaises(ValueError):
            manager.delete(second["id"])

    def test_max_profiles_and_resolution(self) -> None:
        manager = AccountManager(self.data_dir)
        for index in range(MAX_ACCOUNTS - 1):
            manager.create(f"Person {index}")
        self.assertEqual(len(manager.list_accounts()), MAX_ACCOUNTS)
        with self.assertRaises(ValueError):
            manager.create("One too many")

        self.assertEqual(manager.resolve(None), "default")
        self.assertEqual(manager.resolve(""), "default")
        self.assertTrue(manager.resolve(manager.list_accounts()[3]["id"]))
        with self.assertRaises(KeyError):
            manager.resolve("acc-unknown")
        self.assertFalse(manager.exists("acc-unknown"))

    def test_corrupt_index_is_repaired(self) -> None:
        manager = AccountManager(self.data_dir)
        manager.create("Mia")
        index_path = self.data_dir / "accounts" / "accounts.json"
        index_path.write_text("{broken", encoding="utf-8")
        repaired = AccountManager(self.data_dir)
        self.assertEqual([a["name"] for a in repaired.list_accounts()], ["You"])
        repaired_data = json.loads(index_path.read_text(encoding="utf-8"))
        self.assertEqual(repaired_data["defaultId"], "default")

        index_path.write_text(json.dumps({
            "version": 1,
            "defaultId": "not-real",
            "accounts": [
                {"id": "default", "name": "You", "createdAt": "2026-01-01T00:00:00Z"},
                {"id": "bad id!", "name": "Bad"},
                {"id": "default", "name": "Duplicate"},
                {"id": "acc-ok123456", "name": "  Leo  "},
            ],
        }), encoding="utf-8")
        loaded = AccountManager(self.data_dir)
        self.assertEqual([(a["id"], a["name"]) for a in loaded.list_accounts()], [("default", "You"), ("acc-ok123456", "Leo")])
        self.assertEqual(loaded.default_id(), "default")


if __name__ == "__main__":
    unittest.main()
