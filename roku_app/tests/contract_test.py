#!/usr/bin/env python3
"""Read-only API contract checks against a running Musify server.

Usage:
  python3 roku_app/tests/contract_test.py [--server-url http://127.0.0.1:8123]
      [--name NAME --password PASSWORD]

Without account details, it checks health, session, and search only. With
account details it also checks home, library, and state response keys. It never
saves state or changes library data.
"""
import argparse
import http.client
import json
import os
import re
import sys
import urllib.parse


def call(base, method, path, body=None, headers=None):
    parsed = urllib.parse.urlparse(base)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=60)
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=hdrs)
    resp = conn.getresponse()
    raw = resp.read()
    hdrs_out = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    try:
        parsed_body = json.loads(raw.decode() or "null")
    except ValueError:
        parsed_body = raw.decode(errors="replace")
    return resp.status, hdrs_out, parsed_body


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server-url", default=os.environ.get("MUSIFY_SERVER_URL", "http://127.0.0.1:8123"))
    parser.add_argument("--name", default=os.environ.get("MUSIFY_TEST_NAME", ""))
    parser.add_argument("--password", default=os.environ.get("MUSIFY_TEST_PASSWORD", ""))
    args = parser.parse_args()
    base = args.server_url.rstrip("/")
    failures = []

    def expect(condition, message):
        if condition:
            print("  OK:", message)
        else:
            failures.append(message)
            print("  FAIL:", message)

    print("Contract checks for", base)
    status, _, health = call(base, "GET", "/api/health")
    expect(status == 200 and isinstance(health, dict), "/api/health returns 200 JSON")
    if isinstance(health, dict):
        expect(health.get("ok") is True and health.get("app") == "Musify", "health ok=true app=Musify")
        expect(isinstance(health.get("version"), str) and bool(health.get("version")), "health has version")
        expect("catalogue" in health, "health has catalogue")
        print("  version:", health.get("version"))

    status, _, sess = call(base, "GET", "/api/auth/session")
    expect(status == 200 and isinstance(sess, dict), "/api/auth/session returns 200 JSON")
    if isinstance(sess, dict):
        expect(sess.get("authenticated") is False, "no session means authenticated=false")
        expect("account" in sess and "version" in sess, "session has account and version")
    status, _, sess = call(base, "GET", "/api/auth/session", headers={"X-Musify-Session": "not-a-real-token"})
    expect(status == 200 and isinstance(sess, dict) and sess.get("authenticated") is False,
           "bogus X-Musify-Session is not authenticated")

    # The login endpoint's cookie header name and JSON fields.
    status, headers, login_bad = call(base, "POST", "/api/auth/login", {"name": "musify-contract-no-such-user", "password": "no-such-password"})
    if status == 401:
        expect(isinstance(login_bad, dict), "bad login returns JSON error")
        print("  OK: bad login returns 401")
    elif status == 429:
        print("  SKIP: login rate limited")
    else:
        expect(False, "bad login should return 401, got %s" % status)

    query = urllib.parse.quote("test")
    status, _, search = call(base, "GET", "/api/search?q=%s&filter=songs" % query)
    if status == 200 and isinstance(search, dict):
        expect(search.get("filter") == "songs", "search filter=songs is echoed")
        expect(isinstance(search.get("songs"), list), "search has songs array")
        expect("query" in search and "albums" in search and "artists" in search and "playlists" in search and "top" in search, "search response has expected keys")
        print("  songs:", len(search.get("songs") or []))
    elif status in (502, 503, 500):
        print("  SKIP: search unavailable on this server right now (status %s); Roku shows an error message" % status)
    else:
        expect(False, "search returned unexpected status %s" % status)

    if args.name and args.password:
        status, headers, login = call(base, "POST", "/api/auth/login", {"name": args.name, "password": args.password})
        cookie = headers.get("set-cookie", "")
        token_match = re.search(r"musify_session=([^;]+)", cookie)
        expect(status in (200, 201) and isinstance(login, dict) and login.get("authenticated") is True, "login succeeds for test account")
        expect(bool(token_match), "login Set-Cookie contains musify_session")
        if not token_match:
            return 1
        token = token_match.group(1)
        auth = {"X-Musify-Session": token}
        status, _, sess = call(base, "GET", "/api/auth/session", headers=auth)
        expect(status == 200 and isinstance(sess, dict) and sess.get("authenticated") is True, "session accepts X-Musify-Session")
        if isinstance(sess, dict) and sess.get("account"):
            expect("id" in sess["account"] and "name" in sess["account"], "account has id and name")
        status, _, home = call(base, "GET", "/api/home", headers=auth)
        expect(status == 200 and isinstance(home, dict), "/api/home returns 200 JSON")
        if isinstance(home, dict):
            for key in ("moods", "shelves", "recent", "playlists", "likedCount", "savedAlbums", "savedArtists", "recentSearches"):
                expect(key in home, "/api/home has " + key)
        status, _, lib = call(base, "GET", "/api/library", headers=auth)
        expect(status == 200 and isinstance(lib, dict), "/api/library returns 200 JSON")
        if isinstance(lib, dict):
            for key in ("version", "liked", "disliked", "playlists", "savedAlbums", "savedArtists", "recent", "recentSearches", "player"):
                expect(key in lib, "/api/library has " + key)
            player = lib.get("player") or {}
            for key in ("tracks", "index", "order", "shuffle", "repeat", "source", "position", "volume"):
                expect(key in player, "player state has " + key)
        status, _, state = call(base, "GET", "/api/state", headers=auth)
        expect(status == 200 and isinstance(state, dict), "/api/state returns 200 JSON")
        if isinstance(state, dict):
            for key in ("tracks", "index", "order", "shuffle", "repeat", "source", "position", "volume"):
                expect(key in state, "/api/state has " + key)
    else:
        print("  SKIP: authenticated checks (pass --name and --password to enable; read-only)")

    if failures:
        print("CONTRACT CHECKS FAILED:", len(failures))
        return 1
    print("CONTRACT CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
