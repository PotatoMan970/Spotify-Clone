#!/usr/bin/env python3
"""Backend checks for the Roku compatibility work.

Starts a temporary Musify server with a temporary data folder and checks:
- /api/health version
- register, login Set-Cookie, X-Musify-Session auth, logout
- /api/state save/restore shape
- /api/stream/{id}?format=m4a converts an old WebM cache file to MP4/AAC
- Range requests return 206 with the same byte count as the MP4 file
"""
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BINARY = os.path.join(ROOT, "target", "release", "musify")
CACHE = os.path.join(ROOT, "data", "audio-cache")
VIDEO_ID = "255EM0m2Gv0"


def request(port, method, path, body=None, headers=None, raw=False):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=data, headers=hdrs)
    resp = conn.getresponse()
    payload = resp.read()
    result = (resp.status, dict(resp.getheaders()), payload)
    conn.close()
    return result if raw else (resp.status, dict(resp.getheaders()), json.loads(payload.decode() or "null"))


def main():
    if not os.path.isfile(BINARY):
        print("missing binary:", BINARY)
        return 1
    source = os.path.join(CACHE, VIDEO_ID + ".audio")
    if not os.path.isfile(source):
        print("missing cached audio:", source)
        return 1
    tmp = tempfile.mkdtemp(prefix="musify_roku_test_")
    proc = None
    try:
        os.makedirs(os.path.join(tmp, "audio-cache"))
        shutil.copyfile(source, os.path.join(tmp, "audio-cache", VIDEO_ID + ".audio"))
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        env = dict(os.environ)
        env["PATH"] = "/home/jacob/.local/bin:" + env.get("PATH", "")
        proc = subprocess.Popen(
            [BINARY, "--host", "127.0.0.1", "--port", str(port), "--data-dir", tmp, "--static-dir", os.path.join(ROOT, "musify", "static")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
        )
        for _ in range(80):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            print("server did not start")
            return 1

        status, _, health = request(port, "GET", "/api/health")
        assert status == 200, (status, health)
        assert health["ok"] is True and health["version"] == "1.0.10", health
        print("health OK:", health["version"])

        status, _, reg = request(port, "POST", "/api/auth/register", {"name": "RokuTest", "password": "secret123"})
        assert status == 201 and reg["authenticated"], (status, reg)
        print("register OK")

        status, headers, login = request(port, "POST", "/api/auth/login", {"name": "RokuTest", "password": "secret123"})
        assert status in (200, 201) and login["authenticated"], (status, login)
        cookie = headers.get("Set-Cookie") or headers.get("set-cookie") or ""
        print("login headers:", [k for k in headers])
        m = re.search(r"musify_session=([^;]+)", cookie)
        assert m, "no musify_session in Set-Cookie: " + cookie
        token = m.group(1)
        print("login OK (token length %d)" % len(token))

        status, _, bad = request(port, "POST", "/api/auth/login", {"name": "RokuTest", "password": "wrong"})
        assert status == 401, (status, bad)
        print("bad login OK:", bad.get("error"))

        auth = {"X-Musify-Session": token}
        status, _, sess = request(port, "GET", "/api/auth/session", headers=auth)
        assert status == 200 and sess["authenticated"] and sess["account"]["name"] == "RokuTest", sess
        print("session OK")

        # Roku state shape: save, read back, new session must see it.
        state = {
            "tracks": [{"videoId": VIDEO_ID, "title": "Test Song", "artist": "Test Artist", "duration": 120}],
            "index": 0, "order": [0], "shuffle": False, "repeat": "off",
            "source": {"type": "liked", "id": "liked", "title": "Liked Songs"},
            "position": 7.5, "volume": 0.8,
        }
        status, _, saved = request(port, "POST", "/api/state", state, headers=auth)
        assert status in (200, 201), (status, saved)
        status, _, lib = request(port, "GET", "/api/library", headers=auth)
        assert status == 200, (status, lib)
        player = lib.get("player") or {}
        assert player.get("index") == 0 and player.get("repeat") == "off", player
        assert player.get("tracks") and player["tracks"][0].get("videoId") == VIDEO_ID, player
        assert abs((player.get("position") or 0) - 7.5) < 0.01, player
        print("state save/library OK")

        status, _, rt = request(port, "GET", "/api/state", headers=auth)
        assert status == 200 and rt.get("tracks"), (status, rt)
        print("state get OK")

        status, _, badlogin = request(port, "GET", "/api/auth/session", headers={"X-Musify-Session": "bogus"})
        assert status == 200 and badlogin["authenticated"] is False, badlogin
        print("invalid session OK")

        # Original path stays WebM.
        status, headers, body = request(port, "GET", "/api/stream/" + VIDEO_ID, raw=True)
        assert status == 200 and headers.get("Content-Type") == "audio/webm", (status, headers)
        print("browser stream OK:", headers.get("Content-Type"), len(body))

        # Roku path converts and serves MP4/AAC.
        status, headers, body = request(port, "GET", "/api/stream/" + VIDEO_ID + "?format=m4a", raw=True)
        assert status == 200 and headers.get("Content-Type") == "audio/mp4", (status, headers)
        assert body[4:8] == b"ftyp", "not an MP4 header: " + repr(body[:16])
        total = len(body)
        converted = os.path.join(tmp, "audio-cache", VIDEO_ID + ".m4a")
        assert os.path.isfile(converted) and os.path.getsize(converted) == total, (os.path.getsize(converted) if os.path.exists(converted) else None, total)
        print("roku stream OK: audio/mp4", total, "bytes")

        # Range request works and matches exact bytes.
        status, headers, part = request(port, "GET", "/api/stream/" + VIDEO_ID + "?format=m4a", headers={"Range": "bytes=100-1099"}, raw=True)
        assert status == 206, (status, headers)
        assert headers.get("Content-Range") == "bytes 100-1099/%d" % total, headers
        assert len(part) == 1000 and part == body[100:1100], (len(part), headers)
        print("range OK:", headers.get("Content-Range"))

        status, headers, part = request(port, "HEAD", "/api/stream/" + VIDEO_ID + "?format=m4a", headers={"Range": "bytes=0-99"}, raw=True)
        assert status == 206 and len(part) == 0, (status, len(part))
        print("HEAD range OK")

        # Second call must reuse the converted file (no new mtime change).
        mtime = os.path.getmtime(converted)
        time.sleep(0.05)
        status, headers, part = request(port, "GET", "/api/stream/" + VIDEO_ID + "?format=m4a", headers={"Range": "bytes=0-15"}, raw=True)
        assert status == 206 and os.path.getmtime(converted) == mtime, status
        print("converted cache reuse OK")

        status, _, out = request(port, "POST", "/api/auth/logout", headers=auth)
        assert status in (200, 204), (status, out)
        status, _, sess = request(port, "GET", "/api/auth/session", headers=auth)
        assert sess["authenticated"] is False, sess
        print("logout OK")
        print("ALL BACKEND ROKU CHECKS PASSED")
        return 0
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
