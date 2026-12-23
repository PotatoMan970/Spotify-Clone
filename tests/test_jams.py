from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from musify.config import Config
from musify.jams import CODE_ALPHABET, CODE_LENGTH, MEMBER_TTL_MS, JamError, JamManager
from musify.server import Application, create_server

STATIC = Path(__file__).resolve().parent.parent / "musify" / "static"


def track(n: int = 1, *, duration: int = 200) -> dict:
    return {"id": f"vid{n:08d}", "title": f"Song {n}", "artist": "Daft Punk", "duration": duration}


class FakeClock:
    def __init__(self, start: int = 1_700_000_000_000):
        self.now = start

    def __call__(self) -> int:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += int(seconds * 1000)


class JamManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.manager = JamManager(clock=self.clock)

    def host(self, name: str = "Alice") -> dict:
        session = self.manager.create(name)
        self.assertIsInstance(session["code"], str)
        self.assertEqual(len(session["code"]), CODE_LENGTH)
        self.assertTrue(all(ch in CODE_ALPHABET for ch in session["code"]))
        self.assertEqual(session["role"], "owner")
        self.assertEqual(session["jam"]["you"]["role"], "owner")
        self.assertEqual(session["jam"]["owner"]["name"], name)
        return session

    def join(self, session: dict, name: str = "Bob") -> dict:
        return self.manager.join(session["code"], name)

    def test_host_join_and_tokens(self) -> None:
        host = self.host()
        guest = self.join(host)
        self.assertEqual(guest["role"], "guest")
        view = self.manager.state(host["code"], guest["token"])
        self.assertEqual(view["you"]["name"], "Bob")
        self.assertEqual(view["owner"]["name"], "Alice")
        self.assertEqual(len(view["members"]), 2)
        self.assertEqual({m["role"] for m in view["members"]}, {"owner", "guest"})
        # Tokens and internal fields never leak into a state view.
        self.assertNotIn("token", json.dumps(view))
        self.assertEqual(view["revision"], 2)
        self.assertEqual(view["position"], 0)

        with self.assertRaises(JamError) as ctx:
            self.manager.state("ZZZZZZ", host["token"])
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(JamError) as ctx:
            self.manager.state(host["code"], "wrong-token")
        self.assertEqual(ctx.exception.status, 401)
        with self.assertRaises(JamError) as ctx:
            self.manager.state(host["code"], "")
        self.assertEqual(ctx.exception.status, 401)

    def test_code_is_normalized_and_invalid_codes_fail(self) -> None:
        host = self.host("Alice")
        # Lowercase and hyphens are accepted on join.
        code = host["code"]
        guest = self.manager.join(f" {code[:3].lower()}-{code[3:].lower()} ", "Bob")
        self.assertEqual(guest["code"], code)
        with self.assertRaises(JamError) as ctx:
            self.manager.join("ABC", "Bob")
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(JamError):
            self.manager.join("IIIIII", "Bob")

    def test_any_member_can_add_insert_remove_and_reorder(self) -> None:
        host = self.host()
        guest = self.join(host)
        code = host["code"]

        view = self.manager.add_tracks(code, guest["token"], track(1))
        self.assertEqual(view["queue"][0]["id"], "vid00000001")
        self.assertEqual(view["index"], 0)
        self.assertFalse(view["playing"])
        view = self.manager.add_tracks(code, guest["token"], [track(2), track(3)])
        self.assertEqual([t["title"] for t in view["queue"]], ["Song 1", "Song 2", "Song 3"])
        # Insert at the front; the current song shifts to index 1.
        view = self.manager.add_tracks(code, host["token"], track(4), index=0)
        self.assertEqual([t["id"] for t in view["queue"]], ["vid00000004", "vid00000001", "vid00000002", "vid00000003"])
        self.assertEqual(view["index"], 1)
        self.assertEqual(view["track"]["id"], "vid00000001")

        # Move upcoming track 3 (index 3) to index 1; current index changes from 1 to 2.
        view = self.manager.move(code, guest["token"], 3, 1)
        self.assertEqual([t["id"] for t in view["queue"]], ["vid00000004", "vid00000003", "vid00000001", "vid00000002"])
        self.assertEqual(view["index"], 2)
        self.assertEqual(view["track"]["id"], "vid00000001")

        # Remove a song before the current one; current index shifts down.
        view = self.manager.remove(code, guest["token"], 0)
        self.assertEqual([t["id"] for t in view["queue"]], ["vid00000003", "vid00000001", "vid00000002"])
        self.assertEqual(view["index"], 1)
        self.assertEqual(view["track"]["id"], "vid00000001")

        with self.assertRaises(JamError) as ctx:
            self.manager.add_tracks(code, guest["token"], {"id": "bad id"})
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(JamError) as ctx:
            self.manager.move(code, guest["token"], 0, 99)
        self.assertEqual(ctx.exception.status, 400)

    def test_removing_current_advances_and_empty_queue_resets(self) -> None:
        host = self.host()
        code = host["code"]
        self.manager.replace_queue(code, host["token"], [track(1), track(2)], index=0, playing=True)
        self.clock.advance(4)
        view = self.manager.remove(code, host["token"], 0)
        self.assertEqual(view["index"], 0)
        self.assertEqual(view["track"]["id"], "vid00000002")
        self.assertEqual(view["position"], 0)
        self.assertTrue(view["playing"])
        view = self.manager.remove(code, host["token"], 0)
        self.assertEqual(view["queue"], [])
        self.assertEqual(view["index"], -1)
        self.assertFalse(view["playing"])
        self.assertEqual(view["position"], 0)
        with self.assertRaises(JamError) as ctx:
            self.manager.play(code, host["token"])
        self.assertEqual(ctx.exception.status, 400)

    def test_only_owner_controls_playback(self) -> None:
        host = self.host()
        guest = self.join(host)
        code = host["code"]
        self.manager.replace_queue(code, host["token"], [track(1, duration=100), track(2)], index=0, playing=True)
        for action, args in (
            ("play", ()), ("pause", ()), ("seek", (10,)), ("next", ()), ("prev", ()),
            ("jump", (1,)), ("replace_queue", ([track(3)],)),
            ("end", ()),
        ):
            with self.subTest(action=action):
                with self.assertRaises(JamError) as ctx:
                    if action == "replace_queue":
                        self.manager.replace_queue(code, guest["token"], args[0])
                    elif action == "seek":
                        self.manager.seek(code, guest["token"], args[0])
                    elif action == "jump":
                        self.manager.jump(code, guest["token"], args[0])
                    elif action == "end":
                        self.manager.end(code, guest["token"])
                    else:
                        getattr(self.manager, action)(code, guest["token"])
                self.assertEqual(ctx.exception.status, 403)

    def test_clock_advances_while_playing_and_freezes_on_pause(self) -> None:
        host = self.host()
        code = host["code"]
        self.manager.replace_queue(code, host["token"], [track(1, duration=300)], index=0, playing=True, position=10)
        view = self.manager.state(code, host["token"])
        self.assertEqual(view["position"], 10)
        self.clock.advance(12.5)
        view = self.manager.state(code, host["token"])
        self.assertAlmostEqual(view["position"], 22.5, places=2)
        paused = self.manager.pause(code, host["token"])
        self.assertFalse(paused["playing"])
        self.assertAlmostEqual(paused["position"], 22.5, places=2)
        self.clock.advance(20)
        view = self.manager.state(code, host["token"])
        self.assertAlmostEqual(view["position"], 22.5, places=2)
        resumed = self.manager.play(code, host["token"])
        self.assertTrue(resumed["playing"])
        self.clock.advance(5)
        view = self.manager.state(code, host["token"])
        self.assertAlmostEqual(view["position"], 27.5, places=2)
        # Position is clamped to the track duration.
        self.clock.advance(500)
        view = self.manager.state(code, host["token"])
        self.assertAlmostEqual(view["position"], 300, places=2)

    def test_seek_next_prev_and_jump(self) -> None:
        host = self.host()
        code = host["code"]
        self.manager.replace_queue(code, host["token"], [track(1, duration=100), track(2, duration=100), track(3, duration=100)], index=0, playing=True)
        view = self.manager.seek(code, host["token"], 40)
        self.assertEqual(view["position"], 40)
        self.clock.advance(5)
        self.assertEqual(self.manager.state(code, host["token"])["position"], 45)

        view = self.manager.next(code, host["token"])
        self.assertEqual(view["index"], 1)
        self.assertEqual(view["track"]["id"], "vid00000002")
        self.assertEqual(view["position"], 0)
        self.assertTrue(view["playing"])

        self.clock.advance(10)
        self.manager.prev(code, host["token"])  # more than 3.5s in -> restart
        view = self.manager.state(code, host["token"])
        self.assertEqual((view["index"], view["position"]), (1, 0))
        self.manager.prev(code, host["token"])  # now go to previous track
        view = self.manager.state(code, host["token"])
        self.assertEqual((view["index"], view["position"]), (0, 0))

        view = self.manager.jump(code, host["token"], 2, playing=True)
        self.assertEqual(view["index"], 2)
        self.assertEqual(view["track"]["id"], "vid00000003")
        self.assertEqual(view["position"], 0)

        self.clock.advance(10)
        view = self.manager.next(code, host["token"])  # end of queue stops
        self.assertEqual(view["index"], 2)
        self.assertFalse(view["playing"])
        self.assertEqual(view["position"], 100)

        with self.assertRaises(JamError) as ctx:
            self.manager.jump(code, host["token"], 9)
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(JamError):
            self.manager.seek(code, host["token"], "not-a-number")

    def test_guest_leave_and_owner_leave_or_end(self) -> None:
        host = self.host()
        guest = self.join(host)
        code = host["code"]
        result = self.manager.leave(code, guest["token"])
        self.assertEqual(result["ended"], False)
        self.assertEqual(len(self.manager.state(code, host["token"])["members"]), 1)
        with self.assertRaises(JamError):
            self.manager.state(code, guest["token"])

        result = self.manager.leave(code, host["token"])
        self.assertEqual(result["ended"], True)
        with self.assertRaises(JamError) as ctx:
            self.manager.state(code, host["token"])
        self.assertEqual(ctx.exception.status, 404)

        host2 = self.host("Carol")
        guest2 = self.join(host2, "Dan")
        ended = self.manager.end(host2["code"], host2["token"])
        self.assertTrue(ended["ended"])
        with self.assertRaises(JamError) as ctx:
            self.manager.state(host2["code"], guest2["token"])
        self.assertEqual(ctx.exception.status, 404)

    def test_owner_kicks_guest_and_guest_loses_access(self) -> None:
        host = self.host()
        guest = self.join(host, "Bob")
        other = self.join(host, "Cara")
        code = host["code"]
        self.manager.replace_queue(code, host["token"], [track(1)], index=0, playing=True)
        self.clock.advance(4)
        view = self.manager.kick(code, host["token"], guest["memberId"])
        self.assertEqual([m["name"] for m in view["members"]], ["Alice", "Cara"])
        self.assertAlmostEqual(view["position"], 4, places=2)
        with self.assertRaises(JamError) as ctx:
            self.manager.state(code, guest["token"])
        self.assertEqual(ctx.exception.status, 401)
        with self.assertRaises(JamError) as ctx:
            self.manager.kick(code, other["token"], host["memberId"])
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(JamError) as ctx:
            self.manager.kick(code, host["token"], host["memberId"])
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(JamError) as ctx:
            self.manager.kick(code, host["token"], "m-missing")
        self.assertEqual(ctx.exception.status, 404)

    def test_stale_guests_are_pruned_but_active_guest_stays(self) -> None:
        host = self.host()
        guest_active = self.join(host, "Active")
        guest_idle = self.join(host, "Idle")
        code = host["code"]
        self.clock.advance(MEMBER_TTL_MS / 1000 + 10)
        # Active guest polls, idle guest does not.
        self.manager.state(code, guest_active["token"])
        view = self.manager.state(code, host["token"])
        names = {m["name"] for m in view["members"]}
        self.assertEqual(names, {"Alice", "Active"})
        with self.assertRaises(JamError):
            self.manager.state(code, guest_idle["token"])

    def test_queue_limit(self) -> None:
        host = self.host()
        with self.assertRaises(JamError) as ctx:
            self.manager.add_tracks(host["code"], host["token"], [track(i) for i in range(501)])
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(JamError) as ctx:
            self.manager.add_tracks(host["code"], host["token"], [])
        self.assertEqual(ctx.exception.status, 400)


class JamServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = FakeClock()
        self.config = Config(static_dir=STATIC, data_dir=Path(self.tmp.name), host="127.0.0.1", port=0)
        self.app = Application(self.config, jams=JamManager(clock=self.clock))
        self.server = create_server(self.config, self.app)
        self.server.RequestHandlerClass.log_message = lambda *args, **kwargs: None
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.base = f"http://127.0.0.1:{self.port}"

    def _stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def json(self, method: str, path: str, body=None, headers: dict | None = None):
        data = None
        request_headers = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base + path, data=data, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                raw = response.read()
                return response.status, json.loads(raw.decode("utf-8")) if raw else None
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read()
                return exc.code, json.loads(raw.decode("utf-8")) if raw else None
            finally:
                exc.close()

    def test_http_jam_lifecycle_and_permissions(self) -> None:
        status, host = self.json("POST", "/api/jams", {"name": "Alice"})
        self.assertEqual(status, 201)
        code = host["code"]
        owner_headers = {"X-Jam-Token": host["token"]}
        self.assertEqual(host["jam"]["code"], code)

        status, guest = self.json("POST", f"/api/jams/{code}/join", {"name": "Bob"})
        self.assertEqual(status, 200)
        guest_headers = {"X-Jam-Token": guest["token"]}
        status, view = self.json("GET", f"/api/jams/{code}", headers=guest_headers)
        self.assertEqual(status, 200)
        self.assertEqual(view["jam"]["you"]["role"], "guest")
        status, error = self.json("GET", f"/api/jams/{code}")
        self.assertEqual((status, "token" in error["error"].lower()), (401, True))
        status, error = self.json("GET", f"/api/jams/{code.lower()}", headers=guest_headers)
        self.assertEqual(status, 200)

        # Guest can add and reorder.
        status, data = self.json("POST", f"/api/jams/{code}/queue", {"track": track(1)}, headers=guest_headers)
        self.assertEqual(status, 200)
        status, data = self.json("POST", f"/api/jams/{code}/queue", {"tracks": [track(2), track(3)]}, headers=guest_headers)
        self.assertEqual(status, 200)
        self.assertEqual(len(data["jam"]["queue"]), 3)
        status, data = self.json("POST", f"/api/jams/{code}/queue/move", {"from": 2, "to": 1}, headers=guest_headers)
        self.assertEqual(status, 200)
        self.assertEqual([t["id"] for t in data["jam"]["queue"]], ["vid00000001", "vid00000003", "vid00000002"])

        # Guest cannot control playback; owner can.
        status, error = self.json("POST", f"/api/jams/{code}/play", {}, headers=guest_headers)
        self.assertEqual(status, 403)
        status, data = self.json("POST", f"/api/jams/{code}/play", {"position": 0}, headers=owner_headers)
        self.assertEqual(status, 200)
        self.assertTrue(data["jam"]["playing"])
        self.clock.advance(5)
        status, data = self.json("GET", f"/api/jams/{code}", headers=guest_headers)
        self.assertEqual(data["jam"]["position"], 5)

        # Only owner can replace the queue or end the jam.
        status, error = self.json("POST", f"/api/jams/{code}/queue/replace", {"tracks": [track(4)]}, headers=guest_headers)
        self.assertEqual(status, 403)
        status, error = self.json("DELETE", f"/api/jams/{code}", headers=guest_headers)
        self.assertEqual(status, 403)

        # Guest leaves; owner leaving ends the jam for everyone.
        status, data = self.json("POST", f"/api/jams/{code}/leave", {}, headers=guest_headers)
        self.assertEqual((status, data["ended"]), (200, False))
        status, data = self.json("POST", f"/api/jams/{code}/leave", {}, headers=owner_headers)
        self.assertEqual((status, data["ended"]), (200, True))
        status, error = self.json("GET", f"/api/jams/{code}", headers=owner_headers)
        self.assertEqual(status, 404)

    def test_http_owner_can_kick_guest(self) -> None:
        status, host = self.json("POST", "/api/jams", {"name": "Alice"})
        self.assertEqual(status, 201)
        code = host["code"]
        owner_headers = {"X-Jam-Token": host["token"]}
        status, guest = self.json("POST", f"/api/jams/{code}/join", {"name": "Bob"})
        self.assertEqual(status, 200)
        guest_headers = {"X-Jam-Token": guest["token"]}

        # Guests cannot remove listeners.
        status, error = self.json("POST", f"/api/jams/{code}/kick", {"memberId": guest["memberId"]}, headers=guest_headers)
        self.assertEqual(status, 403)
        # The owner cannot remove themselves.
        status, error = self.json("POST", f"/api/jams/{code}/kick", {"memberId": host["memberId"]}, headers=owner_headers)
        self.assertEqual(status, 400)

        status, data = self.json("POST", f"/api/jams/{code}/kick", {"memberId": guest["memberId"]}, headers=owner_headers)
        self.assertEqual(status, 200)
        self.assertEqual([m["name"] for m in data["jam"]["members"]], ["Alice"])
        status, error = self.json("GET", f"/api/jams/{code}", headers=guest_headers)
        self.assertEqual(status, 401)
        status, data = self.json("GET", f"/api/jams/{code}", headers=owner_headers)
        self.assertEqual(status, 200)
        self.assertEqual(data["jam"]["code"], code)

    def test_http_validation_and_bad_codes(self) -> None:
        status, error = self.json("POST", "/api/jams/ABC/join", {})
        self.assertEqual(status, 404)
        status, error = self.json("POST", "/api/jams", None)
        self.assertEqual(status, 201)
        code = error["code"]
        token = {"X-Jam-Token": error["token"]}
        status, error = self.json("POST", f"/api/jams/{code}/queue", {"track": {"id": "bad id"}}, headers=token)
        self.assertEqual(status, 400)
        status, error = self.json("POST", f"/api/jams/{code}/seek", {}, headers=token)
        self.assertEqual(status, 400)
        status, error = self.json("POST", f"/api/jams/{code}/next", {}, headers=token)
        self.assertEqual(status, 400)
        status, error = self.json("POST", f"/api/jams/{code}/queue/remove", {"index": 5}, headers=token)
        self.assertEqual(status, 400)
        status, error = self.json("POST", f"/api/jams/{code}/unknown", {}, headers=token)
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
