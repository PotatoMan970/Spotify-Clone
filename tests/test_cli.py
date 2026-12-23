from __future__ import annotations

import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from musify.cli import main as cli_main
from musify.config import Config
from musify.jams import JamManager
from musify.lyrics import LyricsService
from musify.server import Application, create_server
from tests.test_server import FakeAudio, FakeYT, STATIC


TRACK1 = {"id": "vidcli0001", "title": "One More Time", "artist": "Daft Punk", "duration": 320}
TRACK2 = {"id": "vidcli0002", "title": "Aerodynamic", "artist": "Daft Punk", "duration": 212}


class CliYT(FakeYT):
    def lyrics(self, video_id):
        self.calls.append(("lyrics", video_id))
        return {
            "videoId": video_id,
            "hasTimestamps": True,
            "source": "YouTube Music",
            "provider": "youtube",
            "lines": [
                {"text": "One more time", "start": 0, "end": 2500},
                {"text": "We are gonna celebrate", "start": 2500, "end": None},
            ],
        }

    def track_brief(self, video_id):
        return {"id": video_id, "title": "One More Time", "artist": "Daft Punk", "duration": 320}


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = Config(static_dir=STATIC, data_dir=Path(self.tmp.name) / "data", host="127.0.0.1", port=0)
        self.yt = CliYT()
        self.audio = FakeAudio()
        self.app = Application(
            self.config,
            yt=self.yt,
            audio=self.audio,
            jams=JamManager(),
            lyrics=LyricsService(yt=self.yt, fetch=lambda url: ""),
        )
        self.server = create_server(self.config, self.app)
        self.server.RequestHandlerClass.log_message = lambda *args, **kwargs: None
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.base = f"http://127.0.0.1:{self.port}"
        self.state_file = str(Path(self.tmp.name) / "cli-state.json")

    def _stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def run_cli(self, *args: str, stdin: str | None = None):
        argv = [*args, "--url", self.base, "--state-file", self.state_file]
        out = io.StringIO()
        err = io.StringIO()
        old_stdin = None
        if stdin is not None:
            import sys
            old_stdin = sys.stdin
            sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli_main(argv)
        finally:
            if old_stdin is not None:
                import sys
                sys.stdin = old_stdin
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *args: str, stdin: str | None = None):
        code, out, err = self.run_cli(*args, "--json", stdin=stdin)
        self.assertEqual(code, 0, f"CLI failed: {err}\n{out}")
        return json.loads(out)

    # ── Basic and profiles ───────────────────────────────────────────────────
    def test_health_and_help(self) -> None:
        data = self.run_json("health")
        self.assertTrue(data["ok"])
        self.assertEqual(data["app"], "Musify")
        code, out, err = self.run_cli("--help")
        self.assertEqual(code, 0)
        self.assertIn("Global options", out)
        code, out, err = self.run_cli("jam", "--help")
        self.assertEqual(code, 0)
        self.assertIn("play-queue", out)

    def test_accounts_create_rename_use_delete(self) -> None:
        data = self.run_json("account", "list")
        self.assertEqual(data["accounts"][0]["id"], "default")
        self.assertEqual(data["accounts"][0]["name"], "You")

        created = self.run_json("account", "create", "Mia")
        account = created["account"]
        self.assertEqual(account["name"], "Mia")
        data = self.run_json("account", "use", "Mia")
        self.assertEqual(data["account"]["id"], account["id"])
        mine = self.run_json("account", "list")
        self.assertIn(account["id"], [a["id"] for a in mine["accounts"]])
        renamed = self.run_json("account", "rename", account["id"], "Maya")
        self.assertEqual(renamed["account"]["name"], "Maya")
        # Saved default profile now selects Maya for account-scoped reads.
        library = self.run_json("library", "show")
        self.assertIn("liked", library)
        deleted = self.run_json("account", "delete", account["id"])
        self.assertNotIn(account["id"], [a["id"] for a in deleted["accounts"]])
        # Saved default was removed; the CLI falls back to the server default.
        library = self.run_json("library", "show")
        self.assertIn("playlists", library)
        self.run_json("account", "use", "default")
        state = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.assertEqual(state["defaultAccount"], "default")

    def test_account_errors(self) -> None:
        code, out, err = self.run_cli("--account", "Nobody", "library", "--json")
        self.assertEqual(code, 1)
        self.assertIn("not found", err)
        error = json.loads(err)
        self.assertEqual(error["status"], None)
        code, out, err = self.run_cli("account", "create", "You", "--json")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err.lower())
        self.assertEqual(json.loads(err)["status"], 400)

    # ── Catalogue and lyrics ─────────────────────────────────────────────────
    def test_search_catalogue_and_lyrics(self) -> None:
        data = self.run_json("search", "daft punk")
        self.assertEqual(data["query"], "daft punk")
        self.assertEqual(data["top"]["id"], "vid00000001")
        songs = self.run_json("search", "daft", "--filter", "songs")
        self.assertEqual(songs["filter"], "songs")
        suggestions = self.run_json("suggest", "daft")
        self.assertIn("daft punk", suggestions["suggestions"])
        album = self.run_json("album", "MPREb_1")
        self.assertEqual(album["id"], "MPREb_1")
        artist = self.run_json("artist", "UCdaft")
        self.assertEqual(artist["name"], "Daft Punk")
        playlist = self.run_json("playlist-catalogue", "PLyt01")
        self.assertEqual(playlist["id"], "PLyt01")
        radio = self.run_json("radio", "dQw4w9WgXcQ")
        self.assertTrue(radio["tracks"])
        home = self.run_json("home")
        self.assertIn("shelves", home)

        lyrics = self.run_json("lyrics", "dQw4w9WgXcQ", "--synced")
        self.assertTrue(lyrics["hasTimestamps"])
        self.assertEqual(lyrics["lines"][1]["text"], "We are gonna celebrate")
        self.assertEqual(lyrics["source"], "YouTube Music")
        code, out, err = self.run_cli("lyrics", "dQw4w9WgXcQ")
        self.assertEqual(code, 0)
        self.assertIn("[0:02] We are gonna celebrate", out)
        self.assertIn("synced", out)

    # ── Library, playlists, state, downloads ─────────────────────────────────
    def test_library_playlists_state_and_downloads(self) -> None:
        track1 = json.dumps(TRACK1)
        track2 = json.dumps(TRACK2)
        liked = self.run_json("library", "like", track1)
        self.assertTrue(liked["liked"])
        library = self.run_json("library", "show")
        self.assertEqual(library["liked"][0]["id"], TRACK1["id"])
        # Second like unlikes.
        unliked = self.run_json("library", "like", track1)
        self.assertFalse(unliked["liked"])
        self.run_json("library", "like", track1)

        album = self.run_json("library", "save-album", json.dumps({"id": "MPREb_1", "title": "Discovery", "artist": "Daft Punk"}))
        self.assertTrue(album["saved"])
        artist = self.run_json("library", "follow-artist", json.dumps({"id": "UCdaft", "name": "Daft Punk"}))
        self.assertTrue(artist["saved"])
        recent = self.run_json("library", "add-recent", track2)
        self.assertEqual(recent["recent"][0]["id"], TRACK2["id"])
        found = self.run_json("library", "search", "one more")
        self.assertTrue(found["tracks"])
        cleared = self.run_json("library", "clear-searches")
        self.assertEqual(cleared["recentSearches"], [])

        created = self.run_json("playlist", "create", "Road Trip", "--description", "Driving")
        playlist_id = created["playlist"]["id"]
        self.run_json("playlist", "add", playlist_id, track1)
        added = self.run_json("playlist", "add", playlist_id, track2, "--position", "0")
        self.assertEqual([t["id"] for t in added["playlist"]["tracks"]], [TRACK2["id"], TRACK1["id"]])
        moved = self.run_json("playlist", "reorder", playlist_id, "1", "0")
        self.assertEqual([t["id"] for t in moved["playlist"]["tracks"]], [TRACK1["id"], TRACK2["id"]])
        updated = self.run_json("playlist", "update", playlist_id, "--name", "Roadtrip")
        self.assertEqual(updated["playlist"]["title"], "Roadtrip")
        listed = self.run_json("playlist", "list")
        self.assertEqual(listed["playlists"][0]["id"], playlist_id)
        removed = self.run_json("playlist", "remove", playlist_id, TRACK2["id"])
        self.assertEqual([t["id"] for t in removed["playlist"]["tracks"]], [TRACK1["id"]])
        self.run_json("playlist", "delete", playlist_id)
        self.assertEqual(self.run_json("playlist", "list")["playlists"], [])

        state = self.run_json("state", "set", json.dumps({"tracks": [TRACK1], "index": 0, "volume": 0.5, "repeat": "all"}))
        self.assertEqual(state["volume"], 0.5)
        read = self.run_json("state", "get")
        self.assertEqual(read["tracks"][0]["id"], TRACK1["id"])
        self.assertEqual(read["repeat"], "all")
        code, out, err = self.run_cli("state", "get")
        self.assertEqual(code, 0)
        self.assertIn("One More Time", out)

        downloaded = self.run_json("downloads", "add", track1)
        self.assertTrue(downloaded["download"]["downloaded"])
        listed_downloads = self.run_json("downloads", "list")
        self.assertEqual(listed_downloads["downloads"][0]["id"], TRACK1["id"])
        removed_download = self.run_json("downloads", "remove", TRACK1["id"])
        self.assertTrue(removed_download["removed"])
        self.assertEqual(self.run_json("downloads", "list")["downloads"], [])

    def test_json_and_stdin_inputs_and_errors(self) -> None:
        created = self.run_json("playlist", "create", "Stdin", "--track", "-", stdin=json.dumps(TRACK1))
        self.assertEqual(created["playlist"]["tracks"][0]["id"], TRACK1["id"])
        track_file = Path(self.tmp.name) / "track.json"
        track_file.write_text(json.dumps(TRACK2), encoding="utf-8")
        added = self.run_json("playlist", "add", created["playlist"]["id"], f"@{track_file}")
        self.assertEqual(len(added["playlist"]["tracks"]), 2)
        code, out, err = self.run_cli("library", "like", "not json", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(err)["status"], None)

    # ── Jams ─────────────────────────────────────────────────────────────────
    def test_jam_cli_host_join_queue_control_leave(self) -> None:
        host = self.run_json("jam", "host", "--name", "Alice")
        code = host["code"]
        self.assertEqual(host["role"], "owner")
        self.assertEqual(len(code), 6)
        self.assertTrue(host["token"])
        # State is available without passing the token again.
        state = self.run_json("jam", "state")
        self.assertEqual(state["jam"]["code"], code)
        self.assertEqual(state["jam"]["you"]["role"], "owner")

        # A second profile joins as a guest with the same CLI state file.
        self.run_json("account", "create", "Bob")
        guest = self.run_json("--account", "Bob", "jam", "join", code, "--json")
        self.assertEqual(guest["role"], "guest")
        self.assertEqual(guest["jam"]["you"]["name"], "Bob")
        bob_state = self.run_json("--account", "Bob", "jam", "state")
        self.assertEqual(bob_state["jam"]["you"]["role"], "guest")

        # Guest can add and reorder songs.
        added = self.run_json("--account", "Bob", "jam", "add", json.dumps(TRACK1))
        self.assertEqual(added["jam"]["queue"][0]["id"], TRACK1["id"])
        self.run_json("jam", "add", json.dumps(TRACK2))
        moved = self.run_json("--account", "Bob", "jam", "move", "1", "0")
        self.assertEqual([t["id"] for t in moved["jam"]["queue"]], [TRACK2["id"], TRACK1["id"]])
        removed = self.run_json("--account", "Bob", "jam", "remove", "1")
        self.assertEqual([t["id"] for t in removed["jam"]["queue"]], [TRACK2["id"]])
        # Add TRACK1 again for playback tests.
        self.run_json("--account", "Bob", "jam", "add", json.dumps(TRACK1))

        # Guest cannot control playback.
        result_code, out, err = self.run_cli("--account", "Bob", "jam", "play", "--json")
        self.assertEqual(result_code, 1)
        self.assertIn("Only the jam owner", err)
        self.assertEqual(json.loads(err)["status"], 403)

        # Owner controls playback.
        played = self.run_json("jam", "play")
        self.assertTrue(played["jam"]["playing"])
        self.assertEqual(played["jam"]["index"], 0)
        seeked = self.run_json("jam", "seek", "12.5")
        self.assertEqual(seeked["jam"]["position"], 12.5)
        paused = self.run_json("jam", "pause")
        self.assertFalse(paused["jam"]["playing"])
        jumped = self.run_json("jam", "jump", "1")
        self.assertEqual(jumped["jam"]["index"], 1)
        self.assertEqual(jumped["jam"]["track"]["id"], TRACK1["id"])
        nxt = self.run_json("jam", "next")
        self.assertEqual(nxt["jam"]["index"], 1)
        self.assertFalse(nxt["jam"]["playing"])

        # Owner play-queue replaces the shared queue.
        replaced = self.run_json("jam", "play-queue", json.dumps(TRACK2), json.dumps(TRACK1), "--index", "1")
        self.assertEqual([t["id"] for t in replaced["jam"]["queue"]], [TRACK2["id"], TRACK1["id"]])
        self.assertEqual(replaced["jam"]["index"], 1)
        self.assertTrue(replaced["jam"]["playing"])

        # watch prints a JSON line for the first state and stops with --max-events.
        watch_code, watch_out, watch_err = self.run_cli("jam", "watch", "--json", "--interval", "0.1", "--max-events", "1")
        self.assertEqual(watch_code, 0, watch_err)
        line = json.loads(watch_out.strip().splitlines()[0])
        self.assertEqual(line["code"], code)
        self.assertEqual(line["revision"], replaced["jam"]["revision"])

        # Guest leaves; owner still sees the jam.
        left = self.run_json("--account", "Bob", "jam", "leave")
        self.assertFalse(left["ended"])
        self.assertEqual(len(self.run_json("jam", "state")["jam"]["members"]), 1)
        # Guest token and active jam were forgotten.
        result_code, out, err = self.run_cli("--account", "Bob", "jam", "state", "--json")
        self.assertEqual(result_code, 1)
        self.assertIn("No jam code", err)

        ended = self.run_json("jam", "end")
        self.assertTrue(ended["ended"])
        result_code, out, err = self.run_cli("jam", "state", "--json")
        self.assertEqual(result_code, 1)

    def test_jam_cli_owner_can_kick_guest(self) -> None:
        host = self.run_json("jam", "host", "--name", "Alice")
        code = host["code"]
        self.run_json("account", "create", "Bob")
        guest = self.run_json("--account", "Bob", "jam", "join", code, "--json")
        kicked = self.run_json("jam", "kick", guest["memberId"])
        self.assertEqual([m["name"] for m in kicked["jam"]["members"]], ["Alice"])
        result_code, out, err = self.run_cli("--account", "Bob", "jam", "state", "--json")
        self.assertEqual(result_code, 1)
        self.assertIn("not in this jam", err)

    def test_jam_cli_explicit_code_token_and_owner_leave(self) -> None:
        host = self.run_json("jam", "host")
        code, token = host["code"], host["token"]
        # No saved state: pass --code and --token explicitly (tools pattern).
        alt_state = str(Path(self.tmp.name) / "other-state.json")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code_rc = cli_main(["jam", "state", "--json", "--url", self.base, "--state-file", alt_state, "--code", code, "--token", token])
        self.assertEqual(code_rc, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["jam"]["code"], code)
        # Owner leaving ends the jam.
        result_code, out_text, err = self.run_cli("jam", "leave", "--json")
        self.assertEqual(result_code, 0, err)
        self.assertTrue(json.loads(out_text)["ended"])
        result_code, out_text, err = self.run_cli("jam", "state", "--json")
        self.assertEqual(result_code, 1)

    def test_generic_api_command(self) -> None:
        data = self.run_json("api", "GET", "/api/health")
        self.assertTrue(data["ok"])
        created = self.run_json("api", "POST", "/api/accounts", "--body", json.dumps({"name": "Tool"}))
        self.assertEqual(created["account"]["name"], "Tool")
        library = self.run_json("api", "GET", "/api/library")
        self.assertIn("liked", library)
        code, out, err = self.run_cli("api", "GET", "/api/does-not-exist", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(err)["status"], 404)

    def test_account_register_login_logout_and_password(self) -> None:
        who = self.run_json("account", "whoami")
        self.assertFalse(who["authenticated"])

        registered = self.run_json("account", "register", "Mia", "--password", "secret123")
        mia = registered["account"]
        self.assertEqual(mia["name"], "Mia")
        self.assertTrue(mia["hasPassword"])
        saved = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.assertTrue(saved["sessions"][self.base])
        self.assertEqual(self.run_json("account", "whoami")["account"]["id"], mia["id"])

        # Account-scoped commands use the saved server session automatically.
        self.assertEqual(self.run_json("library", "show")["liked"], [])
        self.run_json("library", "like", json.dumps(TRACK1))
        self.assertEqual([t["id"] for t in self.run_json("library", "show")["liked"]], [TRACK1["id"]])
        self.assertEqual(self.ctx_default_library()["liked"], [])

        logged_out = self.run_json("account", "logout")
        self.assertTrue(logged_out["ok"])
        saved = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.assertNotIn(self.base, saved.get("sessions", {}))
        self.assertFalse(self.run_json("account", "whoami")["authenticated"])

        code, out, err = self.run_cli("account", "login", "Mia", "--password", "wrong", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(err)["status"], 401)
        signed_in = self.run_json("account", "login", "mia", "--password", "secret123")
        self.assertEqual(signed_in["account"]["id"], mia["id"])
        self.assertEqual(self.run_json("account", "whoami")["account"]["name"], "Mia")
        self.assertTrue(saved and json.loads(Path(self.state_file).read_text(encoding="utf-8"))["sessions"][self.base])

        # Change the password, then the old password stops working.
        changed = self.run_json("account", "password", "--current", "secret123", "--new-password", "newpass1")
        self.assertTrue(changed["account"]["hasPassword"])
        self.run_json("account", "logout")
        code, _, err = self.run_cli("account", "login", "Mia", "--password", "secret123", "--json")
        self.assertEqual((code, json.loads(err)["status"]), (1, 401))
        self.assertEqual(self.run_json("account", "login", "Mia", "--password", "newpass1")["account"]["name"], "Mia")

        # The legacy --account header still lets tools pick another account.
        other = self.run_json("account", "create", "Bob")
        self.assertFalse(other["account"]["hasPassword"])
        bob_library = self.run_json("--account", "Bob", "library", "show")
        self.assertEqual(bob_library["liked"], [])
        mine = self.run_json("library", "show")
        self.assertEqual([t["id"] for t in mine["liked"]], [TRACK1["id"]])

    def ctx_default_library(self) -> dict:
        # Read another account through the existing header override without
        # touching this test's saved CLI session.
        return self.run_json("--account", "default", "library", "show")


if __name__ == "__main__":
    unittest.main()
