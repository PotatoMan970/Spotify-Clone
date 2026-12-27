from __future__ import annotations

import json
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from musify.audio import AudioError, ResolvedStream, TransportResponse
from musify.config import Config
from musify.server import Application, create_server
from musify.ytmusic import UpstreamError

STATIC = Path(__file__).resolve().parent.parent / "musify" / "static"
VIDEO = "dQw4w9WgXcQ"


def track(n: int = 1) -> dict:
    return {
        "id": f"vid{n:08d}",
        "title": f"Song {n}",
        "artist": "Daft Punk",
        "artists": [{"name": "Daft Punk", "id": "UCdaft"}],
        "duration": 215,
        "thumbnail": f"https://i.ytimg.com/vi/vid{n:08d}/mqdefault.jpg",
        "album": {"id": "MPREb_1", "name": "Discovery"},
    }


class FakeYT:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail_home = False
        self.fail_album = False
        self.album_data: dict = {"type": "album", "id": "MPREb_1", "title": "Discovery", "artist": "Daft Punk", "tracks": [track(1)]}

    def home(self):
        self.calls.append(("home",))
        if self.fail_home:
            raise UpstreamError("YouTube Music is not answering")
        return {
            "moods": [{"title": "Chill", "params": "ggMPOg1uX1JOQWZFeDByc2Jm"}],
            "shelves": [{"title": "Made for you", "items": [
                {"type": "playlist", "id": "PLhome01", "title": "Mix", "author": "YouTube Music", "thumbnail": ""},
            ]}],
        }

    def search(self, query, filter="all"):
        self.calls.append(("search", query, filter))
        return {
            "query": query, "filter": filter,
            "top": {**track(1), "type": "track"},
            "songs": [{**track(1), "type": "track"}],
            "albums": [{"type": "album", "id": "MPREb_1", "title": "Discovery", "artist": "Daft Punk"}],
            "artists": [{"type": "artist", "id": "UCdaft", "title": "Daft Punk", "name": "Daft Punk"}],
            "playlists": [], "videos": [],
        }

    def suggestions(self, query):
        self.calls.append(("suggestions", query))
        return ["daft punk", "daft punk instant crush"] if query else []

    def browse(self, params, title=""):
        self.calls.append(("browse", params, title))
        return {"title": title or "Chill", "playlists": [{"type": "playlist", "id": "PLbrowse1", "title": "Chill Mix", "author": "YouTube Music"}]}

    def album(self, album_id):
        self.calls.append(("album", album_id))
        if self.fail_album:
            raise UpstreamError("Album is unavailable")
        return {**self.album_data, "id": album_id}

    def artist(self, artist_id):
        self.calls.append(("artist", artist_id))
        return {"type": "artist", "id": artist_id, "title": "Daft Punk", "name": "Daft Punk", "top_tracks": [{**track(1), "type": "track"}]}

    def playlist(self, playlist_id):
        self.calls.append(("playlist", playlist_id))
        return {"type": "playlist", "id": playlist_id, "title": "YouTube Mix", "author": "YouTube Music", "tracks": [{**track(2), "type": "track"}]}

    def radio(self, video_id):
        self.calls.append(("radio", video_id))
        return {"seed": video_id, "tracks": [{**track(3), "type": "track"}]}

    def lyrics(self, video_id):
        self.calls.append(("lyrics", video_id))
        return {
            "videoId": video_id,
            "hasTimestamps": False,
            "source": "YouTube Music",
            "provider": "youtube",
            "plain": "La la la",
            "lines": [{"text": "La la la", "start": None, "end": None}],
        }


class FakeAudio:
    body = bytes(range(100))

    def __init__(self) -> None:
        self.resolve_calls: list[str] = []
        self.upstream_calls: list[tuple[str, str | None]] = []

    def resolve(self, video_id: str) -> ResolvedStream:
        self.resolve_calls.append(video_id)
        if video_id == "badid123":
            raise AudioError("no playable audio format")
        return ResolvedStream(video_id=video_id, url=f"https://cdn.example/{video_id}", mime_type="audio/mp4", client="fake")

    def open_upstream(self, stream: ResolvedStream, range_header: str | None = None) -> TransportResponse:
        self.upstream_calls.append((stream.video_id, range_header))
        body = self.body
        if range_header:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
            if not match:
                raise AudioError("invalid range")
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else len(body) - 1
            end = min(end, len(body) - 1)
            if start > end or start >= len(body):
                return TransportResponse(416, {"content-range": f"bytes */{len(body)}"}, body=b"")
            chunk = body[start : end + 1]
            return TransportResponse(206, {
                "content-length": str(len(chunk)),
                "content-range": f"bytes {start}-{end}/{len(body)}",
                "content-type": "audio/mp4", "accept-ranges": "bytes",
            }, body=chunk)
        return TransportResponse(200, {
            "content-length": str(len(body)), "content-type": "audio/mp4", "accept-ranges": "bytes",
        }, body=body)


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = Config(static_dir=STATIC, data_dir=Path(self.tmp.name), host="127.0.0.1", port=0)
        self.yt = FakeYT()
        self.audio = FakeAudio()
        self.app = Application(self.config, yt=self.yt, audio=self.audio)
        self.server = create_server(self.config, self.app)
        self.server.RequestHandlerClass.log_message = lambda *args, **kwargs: None  # quiet test output
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.base = f"http://127.0.0.1:{self.port}"

    def _stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def request(self, method: str, path: str, body=None, headers: dict | None = None):
        url = self.base + path
        data = None
        request_headers = dict(headers or {})
        if body is not None:
            data = body if isinstance(body, (bytes, bytearray)) else json.dumps(body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()
            finally:
                exc.close()

    def json(self, method: str, path: str, body=None, headers: dict | None = None):
        status, response_headers, raw = self.request(method, path, body, headers)
        return status, response_headers, json.loads(raw.decode("utf-8")) if raw else None

    # ── Static site and PWA assets ───────────────────────────────────────────
    def test_index_page_and_module_entry(self) -> None:
        status, headers, raw = self.request("GET", "/")
        html = raw.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn('<script type="module" src="/static/js/app.js"></script>', html)
        self.assertIn('rel="manifest" href="/static/manifest.json"', html)
        self.assertIn('name="apple-mobile-web-app-capable" content="yes"', html)
        self.assertIn('rel="apple-touch-icon"', html)
        self.assertIn('viewport-fit=cover', html)
        self.assertIn('<audio id="audio" preload="metadata" playsinline>', html)
        self.assertIn('class="mobile-nav"', html)

    def test_every_shell_asset_is_served(self) -> None:
        expected = {
            "/static/app.css": "text/css",
            "/static/js/core.js": "text/javascript",
            "/static/js/player.js": "text/javascript",
            "/static/js/pages.js": "text/javascript",
            "/static/js/app.js": "text/javascript",
            "/static/favicon.svg": "image/svg+xml",
            "/static/icon-180.png": "image/png",
            "/static/icon-192.png": "image/png",
            "/static/icon-512.png": "image/png",
        }
        for path, mime in expected.items():
            with self.subTest(path=path):
                status, headers, raw = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertIn(mime, headers["content-type"])
                self.assertGreater(len(raw), 50)
        status, headers, raw = self.request("GET", "/favicon.ico")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", headers["content-type"])

    def test_manifest_is_valid_and_icons_exist(self) -> None:
        status, headers, raw = self.request("GET", "/static/manifest.json")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers["content-type"])
        manifest = json.loads(raw.decode("utf-8"))
        self.assertEqual(manifest["name"], "Musify")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["scope"], "/")
        self.assertTrue(manifest["start_url"].startswith("/#/home"))
        sizes = {icon["sizes"] for icon in manifest["icons"]}
        self.assertEqual(sizes, {"192x192", "512x512"})
        for icon in manifest["icons"]:
            with self.subTest(icon=icon["src"]):
                status, _, _ = self.request("GET", icon["src"])
                self.assertEqual(status, 200)

    def test_service_worker_scope_header_and_contents(self) -> None:
        status, headers, raw = self.request("GET", "/static/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("text/javascript", headers["content-type"])
        self.assertEqual(headers.get("service-worker-allowed"), "/")
        text = raw.decode("utf-8")
        self.assertIn("/static/js/app.js", text)
        self.assertIn("url.pathname.startsWith('/api/')", text)
        # Other static files must not get the scope header.
        _, other_headers, _ = self.request("GET", "/static/app.css")
        self.assertNotIn("service-worker-allowed", other_headers)

    def test_static_path_traversal_and_unknown_paths(self) -> None:
        for path in ("/static/../config.py", "/static/..%2fconfig.py", "/static/%2e%2e/musify/config.py", "/static/does-not-exist.js", "/nope"):
            with self.subTest(path=path):
                status, _, raw = self.request("GET", path)
                self.assertEqual(status, 404)
                self.assertIn("error", json.loads(raw.decode("utf-8")))

    # ── Health and config ────────────────────────────────────────────────────
    def test_health_and_default_port(self) -> None:
        status, _, data = self.json("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["app"], "Musify")
        self.assertTrue(data["ok"])
        self.assertEqual(data["catalogue"], "YouTube Music")
        self.assertEqual(Config().port, 8123)

    def test_create_server_needs_both_tls_files(self) -> None:
        bad = Config(static_dir=STATIC, data_dir=Path(self.tmp.name), port=0, certfile=Path("/tmp/cert.pem"))
        with self.assertRaises(ValueError):
            create_server(bad)

    # ── Catalogue routes ─────────────────────────────────────────────────────
    def test_home_combines_youtube_music_and_local_library(self) -> None:
        status, _, data = self.json("GET", "/api/home")
        self.assertEqual(status, 200)
        self.assertEqual(data["moods"][0]["title"], "Chill")
        self.assertEqual(data["shelves"][0]["items"][0]["id"], "PLhome01")
        self.assertEqual(data["likedCount"], 0)
        self.assertNotIn("upstreamError", data)

        self.json("POST", "/api/library/like", {"track": track(1)})
        self.json("POST", "/api/library/playlists", {"name": "My Mix", "track": track(1)})
        self.json("POST", "/api/library/recent", {"track": track(2)})
        status, _, data = self.json("GET", "/api/home")
        self.assertEqual(data["likedCount"], 1)
        self.assertEqual(len(data["playlists"]), 2)
        summary = data["playlists"][0]
        self.assertEqual(summary["title"], "My Mix")
        self.assertEqual(data["playlists"][1]["id"], "disliked-songs")
        self.assertEqual(summary["trackCount"], 1)
        self.assertNotIn("tracks", summary)
        self.assertEqual(summary["thumbnail"], track(1)["thumbnail"])
        self.assertEqual([t["id"] for t in data["recent"]], [track(2)["id"]])
        self.assertIn("savedAlbums", data)

    def test_home_survives_upstream_failure(self) -> None:
        self.yt.fail_home = True
        status, _, data = self.json("GET", "/api/home")
        self.assertEqual(status, 200)
        self.assertEqual(data["shelves"], [])
        self.assertEqual(data["moods"], [])
        self.assertIn("not answering", data["upstreamError"])

    def test_search_and_suggestions(self) -> None:
        status, _, data = self.json("GET", "/api/search?q=daft%20punk&filter=songs")
        self.assertEqual(status, 200)
        self.assertEqual(data["query"], "daft punk")
        self.assertEqual(data["filter"], "songs")
        self.assertEqual(data["songs"][0]["title"], "Song 1")
        self.assertIn(("search", "daft punk", "songs"), self.yt.calls)

        status, _, data = self.json("GET", "/api/search?q=daft")
        self.assertEqual(data["filter"], "all")

        status, _, data = self.json("GET", "/api/suggestions?q=da")
        self.assertEqual(data, {"suggestions": ["daft punk", "daft punk instant crush"]})
        status, _, data = self.json("GET", "/api/suggestions?q=")
        self.assertEqual(data, {"suggestions": []})

    def test_catalogue_detail_routes(self) -> None:
        status, _, data = self.json("GET", "/api/album/MPREb_1")
        self.assertEqual((status, data["id"], data["tracks"][0]["id"]), (200, "MPREb_1", track(1)["id"]))
        status, _, data = self.json("GET", "/api/artist/UCdaft")
        self.assertEqual((status, data["name"]), (200, "Daft Punk"))
        status, _, data = self.json("GET", "/api/yt/playlist/PLhome01")
        self.assertEqual((status, data["tracks"][0]["id"]), (200, track(2)["id"]))
        status, _, data = self.json("GET", "/api/radio/dQw4w9WgXcQ")
        self.assertEqual((status, data["seed"], data["tracks"][0]["id"]), (200, VIDEO, track(3)["id"]))
        status, _, data = self.json("GET", "/api/lyrics/dQw4w9WgXcQ")
        self.assertEqual(status, 200)
        self.assertEqual(data["lines"][0]["text"], "La la la")
        self.assertFalse(data["hasTimestamps"])
        status, _, data = self.json("GET", "/api/browse?params=ggMPOg1uX1JOQWZFeDByc2Jm&title=Chill")
        self.assertEqual((status, data["title"]), (200, "Chill"))

    def test_invalid_ids_and_params_are_rejected(self) -> None:
        bad_paths = [
            "/api/album/%21", "/api/album/a", "/api/artist/..%2Fbad", "/api/yt/playlist/a",
            "/api/radio/bad%20id", "/api/lyrics/%21", "/api/browse?params=bad%20params",
            "/api/browse",
        ]
        for path in bad_paths:
            with self.subTest(path=path):
                status, _, data = self.json("GET", path)
                self.assertEqual(status, 400)
                self.assertIn("error", data)

    def test_upstream_errors_become_502(self) -> None:
        self.yt.fail_album = True
        status, _, data = self.json("GET", "/api/album/MPREb_1")
        self.assertEqual(status, 502)
        self.assertIn("unavailable", data["error"])
        status, _, data = self.json("GET", "/api/nope")
        self.assertEqual(status, 404)

    # ── Library routes ───────────────────────────────────────────────────────
    def test_library_like_album_artist_and_validation(self) -> None:
        status, _, data = self.json("GET", "/api/library")
        self.assertEqual(status, 200)
        self.assertEqual(data["liked"], [])
        self.assertEqual([p["id"] for p in data["playlists"]], ["disliked-songs"])
        self.assertEqual(data["disliked"], [])

        status, _, data = self.json("POST", "/api/library/like", {"track": track(1)})
        self.assertEqual((status, data["liked"]), (200, True))
        self.assertEqual([t["id"] for t in data["library"]["liked"]], [track(1)["id"]])
        status, _, data = self.json("POST", "/api/library/like", {"track": track(1)})
        self.assertEqual((status, data["liked"]), (200, False))
        self.assertEqual(data["library"]["liked"], [])
        status, _, data = self.json("POST", "/api/library/like", {"track": {"id": "", "title": "bad"}})
        self.assertEqual(status, 400)

        status, _, data = self.json("POST", "/api/library/albums", {"album": {"id": "MPREb_1", "title": "Discovery", "artist": "Daft Punk"}})
        self.assertEqual((status, data["saved"]), (200, True))
        status, _, data = self.json("POST", "/api/library/artists", {"artist": {"id": "UCdaft", "name": "Daft Punk"}})
        self.assertEqual((status, data["saved"]), (200, True))
        status, _, data = self.json("POST", "/api/library/albums", {"album": {"id": "x"}})
        self.assertEqual(status, 400)

    def test_library_dislike_and_managed_playlist(self) -> None:
        status, _, data = self.json("POST", "/api/library/dislike", {"track": track(1)})
        self.assertEqual((status, data["disliked"]), (200, True))
        self.assertEqual([t["id"] for t in data["library"]["disliked"]], [track(1)["id"]])
        special = next(p for p in data["library"]["playlists"] if p["id"] == "disliked-songs")
        self.assertEqual((special["title"], special["trackCount"]), ("Disliked Songs", 1))
        self.assertEqual([t["id"] for t in special["tracks"]], [track(1)["id"]])

        status, _, data = self.json("POST", "/api/library/like", {"track": track(1)})
        self.assertEqual((status, data["liked"]), (200, True))
        self.assertEqual(data["library"]["disliked"], [])
        special = next(p for p in data["library"]["playlists"] if p["id"] == "disliked-songs")
        self.assertEqual(special["trackCount"], 0)

        self.json("POST", "/api/library/like", {"track": track(2)})
        status, _, data = self.json("POST", "/api/library/dislike", {"track": track(2)})
        self.assertEqual((status, data["disliked"]), (200, True))
        self.assertEqual([t["id"] for t in data["library"]["liked"]], [track(1)["id"]])

        status, _, data = self.json("POST", "/api/library/playlists/disliked-songs/remove", {"video_id": track(2)["id"]})
        self.assertEqual((status, data["playlist"]["trackCount"]), (200, 0))
        status, _, data = self.json("GET", "/api/library")
        self.assertEqual(data["disliked"], [])

        status, _, data = self.json("DELETE", "/api/library/playlists/disliked-songs")
        self.assertEqual(status, 400)
        status, _, data = self.json("PUT", "/api/library/playlists/disliked-songs", {"name": "Other"})
        self.assertEqual(status, 400)
        status, _, data = self.json("POST", "/api/library/playlists/disliked-songs/tracks", {"track": track(3)})
        self.assertEqual(status, 400)
        status, _, data = self.json("POST", "/api/library/playlists/disliked-songs/reorder", {"from": 0, "to": 0})
        self.assertEqual(status, 400)

    def test_library_playlist_routes(self) -> None:
        status, _, data = self.json("POST", "/api/library/playlists", {"name": "Road trip", "description": "Car songs", "track": track(1)})
        self.assertEqual(status, 201)
        pid = data["playlist"]["id"]
        self.assertEqual(data["playlist"]["trackCount"], 1)
        self.assertEqual(len(data["library"]["playlists"]), 2)
        self.assertEqual(data["library"]["playlists"][0]["id"], pid)

        status, _, data = self.json("POST", f"/api/library/playlists/{pid}/tracks", {"track": track(2)})
        self.assertEqual((status, data["playlist"]["trackCount"]), (200, 2))
        status, _, data = self.json("POST", f"/api/library/playlists/{pid}/tracks", {"track": track(3), "position": 0})
        self.assertEqual([t["id"] for t in data["playlist"]["tracks"]], [track(3)["id"], track(1)["id"], track(2)["id"]])
        status, _, data = self.json("POST", f"/api/library/playlists/{pid}/reorder", {"from": 2, "to": 1})
        self.assertEqual([t["id"] for t in data["playlist"]["tracks"]], [track(3)["id"], track(2)["id"], track(1)["id"]])
        status, _, data = self.json("POST", f"/api/library/playlists/{pid}/remove", {"video_id": track(2)["id"]})
        self.assertEqual([t["id"] for t in data["playlist"]["tracks"]], [track(3)["id"], track(1)["id"]])

        status, _, data = self.json("PUT", f"/api/library/playlists/{pid}", {"name": "Renamed", "description": "New"})
        self.assertEqual((status, data["playlist"]["title"], data["playlist"]["description"]), (200, "Renamed", "New"))

        status, _, data = self.json("GET", "/api/library/search?q=renamed")
        self.assertEqual([p["id"] for p in data["playlists"]], [pid])
        self.assertEqual(data["tracks"], [])
        # Playlist tracks are not in liked songs or recent plays, so track search is empty here.
        status, _, data = self.json("GET", "/api/library/search?q=daft")
        self.assertEqual(data["tracks"], [])

        status, _, data = self.json("DELETE", f"/api/library/playlists/{pid}")
        self.assertEqual((status, [p["id"] for p in data["library"]["playlists"]]), (200, ["disliked-songs"]))
        status, _, data = self.json("DELETE", f"/api/library/playlists/{pid}")
        self.assertEqual(status, 404)
        status, _, data = self.json("POST", "/api/library/playlists", {"name": "   "})
        self.assertEqual(status, 400)
        status, _, data = self.json("POST", "/api/library/playlists", {"name": "x", "track": {"id": "../bad", "title": "bad"}})
        self.assertEqual(status, 400)
        status, _, data = self.json("POST", f"/api/library/playlists/{pid}/remove", {"video_id": "missing"})
        self.assertEqual(status, 404)

    def test_recent_plays_and_searches(self) -> None:
        status, _, data = self.json("POST", "/api/library/recent", {"track": track(1), "context": {"type": "album", "id": "MPREb_1", "title": "Discovery"}})
        self.assertEqual(status, 200)
        self.assertEqual(data["recent"][0]["id"], track(1)["id"])
        self.assertEqual(data["recent"][0]["context"]["title"], "Discovery")

        status, _, data = self.json("POST", "/api/search/recent", {"query": "daft punk"})
        self.assertEqual((status, data["recentSearches"]), (200, ["daft punk"]))
        status, _, data = self.json("POST", "/api/search/recent", {"query": "Björk"})
        self.assertEqual(data["recentSearches"], ["Björk", "daft punk"])
        status, _, data = self.json("DELETE", "/api/search/recent")
        self.assertEqual((status, data["recentSearches"]), (200, []))

    # ── Player state ─────────────────────────────────────────────────────────
    def test_player_state_round_trip_and_validation(self) -> None:
        status, _, data = self.json("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(data["tracks"], [])
        self.assertEqual(data["index"], -1)

        saved = {
            "tracks": [track(2), track(1)], "index": 0, "order": [0, 1], "shuffle": True, "repeat": "all",
            "source": {"type": "album", "id": "MPREb_1", "title": "Discovery"}, "position": 42.5, "volume": 0.35,
        }
        status, _, data = self.json("PUT", "/api/state", saved)
        self.assertEqual(status, 200)
        self.assertEqual([t["id"] for t in data["tracks"]], [track(2)["id"], track(1)["id"]])
        self.assertEqual((data["index"], data["shuffle"], data["repeat"]), (0, True, "all"))
        self.assertEqual((data["position"], data["volume"]), (42.5, 0.35))
        self.assertEqual(data["source"]["title"], "Discovery")

        status, _, data = self.json("GET", "/api/state")
        self.assertEqual(data["tracks"][0]["id"], track(2)["id"])

        status, _, data = self.json("PUT", "/api/state", ["not", "an", "object"])
        self.assertEqual(status, 400)
        status, _, data = self.json("POST", "/api/state", {"volume": 2, "position": -10})
        self.assertEqual((status, data["volume"], data["position"]), (200, 1.0, 0.0))

    def test_invalid_json_body_is_rejected(self) -> None:
        status, _, raw = self.request("POST", "/api/library/like", body=b"{not json", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertIn("invalid JSON", json.loads(raw.decode("utf-8"))["error"])

    # ── Audio relay ──────────────────────────────────────────────────────────
    def test_stream_relays_full_audio(self) -> None:
        status, headers, body = self.request("GET", f"/api/stream/{VIDEO}")
        self.assertEqual(status, 200)
        self.assertEqual(body, FakeAudio.body)
        self.assertEqual(headers["content-type"], "audio/mp4")
        self.assertEqual(headers["content-length"], str(len(FakeAudio.body)))
        self.assertEqual(headers["accept-ranges"], "bytes")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(self.audio.resolve_calls, [VIDEO])
        self.assertEqual(self.audio.upstream_calls, [(VIDEO, None)])

    def test_stream_relays_range_requests(self) -> None:
        status, headers, body = self.request("GET", f"/api/stream/{VIDEO}", headers={"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(body, FakeAudio.body[10:20])
        self.assertEqual(headers["content-range"], "bytes 10-19/100")
        self.assertEqual(headers["content-length"], "10")
        self.assertEqual(headers["accept-ranges"], "bytes")
        self.assertEqual(self.audio.upstream_calls[-1], (VIDEO, "bytes=10-19"))

        status, headers, body = self.request("GET", f"/api/stream/{VIDEO}", headers={"Range": "bytes=90-"})
        self.assertEqual(status, 206)
        self.assertEqual(body, FakeAudio.body[90:])

        status, headers, body = self.request("GET", f"/api/stream/{VIDEO}", headers={"Range": "bytes=500-600"})
        self.assertEqual(status, 416)
        self.assertEqual(headers["content-range"], "bytes */100")

    def test_stream_head_request_has_headers_and_no_body(self) -> None:
        status, headers, body = self.request("HEAD", f"/api/stream/{VIDEO}")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(headers["content-length"], "100")
        self.assertEqual(headers["content-type"], "audio/mp4")

    def test_stream_validation_and_audio_errors(self) -> None:
        status, _, data = self.json("GET", "/api/stream/bad%20id")
        self.assertEqual(status, 400)
        status, _, data = self.json("GET", "/api/stream/badid123")
        self.assertEqual(status, 502)
        self.assertIn("no playable audio format", data["error"])
        self.assertEqual(self.audio.resolve_calls, ["badid123"])

    # ── Family profiles ──────────────────────────────────────────────────────
    def test_accounts_api_and_library_isolation(self) -> None:
        status, _, data = self.json("GET", "/api/accounts")
        self.assertEqual(status, 200)
        self.assertEqual(data["defaultId"], "default")
        self.assertEqual([(a["id"], a["name"]) for a in data["accounts"]], [("default", "You")])
        self.assertTrue(data["downloads"])

        status, _, data = self.json("POST", "/api/accounts", {"name": "  Mia  "})
        self.assertEqual(status, 201)
        mia = data["account"]
        self.assertEqual(mia["name"], "Mia")
        self.assertTrue(mia["id"].startswith("acc-"))
        self.assertEqual(len(data["accounts"]), 2)
        mia_headers = {"X-Musify-Account": mia["id"]}

        status, _, _ = self.json("POST", "/api/accounts", {"name": "mia"})
        self.assertEqual(status, 400)
        status, _, _ = self.json("POST", "/api/accounts", {"name": "   "})
        self.assertEqual(status, 400)
        status, _, _ = self.json("POST", "/api/accounts", {"name": "x" * 41})
        self.assertEqual(status, 400)

        # Mia's likes and queue stay out of the default profile.
        status, _, data = self.json("POST", "/api/library/like", {"track": track(1)}, headers=mia_headers)
        self.assertEqual((status, data["liked"]), (200, True))
        status, _, data = self.json("PUT", "/api/state", {"tracks": [track(2)], "index": 0}, headers=mia_headers)
        self.assertEqual(status, 200)
        status, _, data = self.json("POST", "/api/search/recent", {"query": "mia query"}, headers=mia_headers)
        self.assertEqual(status, 200)

        status, _, data = self.json("GET", "/api/library", headers=mia_headers)
        self.assertEqual([t["id"] for t in data["liked"]], [track(1)["id"]])
        status, _, data = self.json("GET", "/api/library")
        self.assertEqual((status, data["liked"], data["recentSearches"]), (200, [], []))
        status, _, data = self.json("GET", "/api/state")
        self.assertEqual((status, data["tracks"], data["index"]), (200, [], -1))
        status, _, data = self.json("GET", "/api/state", headers=mia_headers)
        self.assertEqual(data["tracks"][0]["id"], track(2)["id"])
        status, _, data = self.json("GET", "/api/home", headers=mia_headers)
        self.assertEqual((status, data["likedCount"]), (200, 1))
        status, _, data = self.json("GET", "/api/home")
        self.assertEqual(data["likedCount"], 0)

        status, _, data = self.json("GET", "/api/library", headers={"X-Musify-Account": "acc-missing"})
        self.assertEqual((status, data["error"]), (404, "account not found"))
        status, _, data = self.json("GET", "/api/home", headers={"X-Musify-Account": "acc-missing"})
        self.assertEqual(status, 404)
        status, _, data = self.json("POST", "/api/library/like", {"track": track(1)}, headers={"X-Musify-Account": "acc-missing"})
        self.assertEqual(status, 404)

        status, _, data = self.json("PUT", f"/api/accounts/{mia['id']}", {"name": "Mia Rose"})
        self.assertEqual((status, data["account"]["name"]), (200, "Mia Rose"))
        status, _, _ = self.json("PUT", f"/api/accounts/{mia['id']}", {"name": "you"})
        self.assertEqual(status, 400)
        status, _, _ = self.json("PUT", "/api/accounts/acc-missing", {"name": "Leo"})
        self.assertEqual(status, 404)
        status, _, data = self.json("GET", "/api/library", headers=mia_headers)
        self.assertEqual([t["id"] for t in data["liked"]], [track(1)["id"]])

        status, _, data = self.json("POST", "/api/accounts", {"name": "Leo"})
        self.assertEqual(status, 201)
        leo_id = data["account"]["id"]
        status, _, data = self.json("DELETE", f"/api/accounts/{mia['id']}")
        self.assertEqual(status, 200)
        self.assertEqual([a["name"] for a in data["accounts"]], ["You", "Leo"])
        self.assertFalse((self.config.data_dir / "accounts" / mia["id"]).exists())
        self.assertEqual(self.json("GET", "/api/library", headers=mia_headers)[0], 404)
        status, _, _ = self.json("DELETE", "/api/accounts/acc-missing")
        self.assertEqual(status, 404)

        self.json("DELETE", f"/api/accounts/{leo_id}")
        status, _, data = self.json("DELETE", "/api/accounts/default")
        self.assertEqual(status, 400)
        self.assertIn("only profile", data["error"].lower())

    # ── Offline downloads ────────────────────────────────────────────────────
    def test_downloads_api_local_stream_and_account_isolation(self) -> None:
        song = track(1)
        vid = song["id"]
        status, _, data = self.json("POST", f"/api/downloads/{vid}", {"track": song})
        self.assertEqual(status, 200)
        self.assertTrue(data["download"]["downloaded"])
        self.assertEqual(data["download"]["size"], 100)
        self.assertEqual([t["id"] for t in data["downloads"]], [vid])
        self.assertEqual(self.audio.resolve_calls, [vid])
        self.assertEqual(self.audio.upstream_calls, [(vid, "bytes=0-1048575")])

        local_file = self.config.data_dir / "accounts" / "default" / "downloads" / f"{vid}.m4a"
        self.assertTrue(local_file.is_file())
        self.assertEqual(local_file.read_bytes(), FakeAudio.body)

        # Local playback never calls the online audio resolver, even for Range.
        status, headers, body = self.request("GET", f"/api/stream/{vid}?account=default")
        self.assertEqual((status, body), (200, FakeAudio.body))
        self.assertEqual(headers["content-type"], "audio/mp4")
        self.assertEqual(headers["content-length"], "100")
        self.assertEqual(self.audio.resolve_calls, [vid])

        status, headers, body = self.request("GET", f"/api/stream/{vid}?account=default", headers={"Range": "bytes=10-19"})
        self.assertEqual((status, body), (206, FakeAudio.body[10:20]))
        self.assertEqual(headers["content-range"], "bytes 10-19/100")
        self.assertEqual(headers["content-length"], "10")
        self.assertEqual(headers["accept-ranges"], "bytes")

        status, headers, body = self.request("GET", f"/api/stream/{vid}?account=default", headers={"Range": "bytes=90-"})
        self.assertEqual((status, body), (206, FakeAudio.body[90:]))
        status, headers, body = self.request("GET", f"/api/stream/{vid}?account=default", headers={"Range": "bytes=-5"})
        self.assertEqual((status, body, headers["content-range"]), (206, FakeAudio.body[-5:], "bytes 95-99/100"))
        status, headers, body = self.request("GET", f"/api/stream/{vid}?account=default", headers={"Range": "bytes=500-600"})
        self.assertEqual((status, body, headers["content-range"]), (416, b"", "bytes */100"))
        status, headers, body = self.request("GET", f"/api/stream/{vid}?account=default", headers={"Range": "bytes=bad"})
        self.assertEqual(status, 416)

        status, headers, body = self.request("HEAD", f"/api/stream/{vid}?account=default")
        self.assertEqual((status, body, headers["content-length"]), (200, b"", "100"))
        # The account header also selects the local copy when the query is absent.
        status, headers, body = self.request("GET", f"/api/stream/{vid}", headers={"X-Musify-Account": "default"})
        self.assertEqual((status, body), (200, FakeAudio.body))
        self.assertEqual(self.audio.resolve_calls, [vid])

        # A second download of the same song is a no-op.
        status, _, data = self.json("POST", f"/api/downloads/{vid}", {"track": song})
        self.assertEqual((status, len(data["downloads"])), (200, 1))
        self.assertEqual(self.audio.resolve_calls, [vid])

        # Another profile has its own download list and directory.
        status, _, created = self.json("POST", "/api/accounts", {"name": "Mia"})
        mia_id = created["account"]["id"]
        mia_headers = {"X-Musify-Account": mia_id}
        status, _, data = self.json("GET", "/api/downloads", headers=mia_headers)
        self.assertEqual((status, data["downloads"]), (200, []))
        self.assertEqual(self.json("GET", f"/api/downloads/{vid}", headers=mia_headers)[0], 404)
        status, headers, body = self.request("GET", f"/api/stream/{vid}?account={mia_id}")
        self.assertEqual((status, body), (200, FakeAudio.body))
        self.assertEqual(self.audio.resolve_calls, [vid, vid])
        self.assertEqual(len(self.audio.upstream_calls), 2)

        status, _, data = self.json("POST", f"/api/downloads/{vid}", {"track": song}, headers=mia_headers)
        self.assertEqual(status, 200)
        mia_file = self.config.data_dir / "accounts" / mia_id / "downloads" / f"{vid}.m4a"
        self.assertTrue(mia_file.is_file())
        self.assertTrue(local_file.is_file())
        self.assertEqual(len(self.json("GET", "/api/downloads")[2]["downloads"]), 1)
        status, _, data = self.json("GET", "/api/downloads", headers=mia_headers)
        self.assertEqual([t["id"] for t in data["downloads"]], [vid])

        self.audio.upstream_calls.clear()
        status, headers, body = self.request("GET", f"/api/stream/{vid}?account={mia_id}")
        self.assertEqual((status, body), (200, FakeAudio.body))
        self.assertEqual(self.audio.upstream_calls, [])

        # Removing a download deletes only that profile's file.
        status, _, data = self.json("DELETE", f"/api/downloads/{vid}", headers=mia_headers)
        self.assertEqual((status, data["removed"], data["downloads"]), (200, True, []))
        self.assertFalse(mia_file.exists())
        self.assertTrue(local_file.is_file())
        status, _, data = self.json("DELETE", f"/api/downloads/{vid}", headers=mia_headers)
        self.assertEqual((status, data["removed"]), (200, False))

        # After deleting the default copy, the stream falls back to the online relay.
        status, _, data = self.json("DELETE", f"/api/downloads/{vid}")
        self.assertEqual((status, data["removed"]), (200, True))
        self.assertFalse(local_file.exists())
        before = len(self.audio.resolve_calls)
        status, headers, body = self.request("GET", f"/api/stream/{vid}?account=default")
        self.assertEqual((status, body), (200, FakeAudio.body))
        self.assertEqual(len(self.audio.resolve_calls), before + 1)

    def test_downloads_validation_and_errors(self) -> None:
        song = track(1)
        bad_account = {"X-Musify-Account": "acc-missing"}
        self.assertEqual(self.json("GET", "/api/downloads", headers=bad_account)[0], 404)
        self.assertEqual(self.json("POST", f"/api/downloads/{song['id']}", {"track": song}, headers=bad_account)[0], 404)
        self.assertEqual(self.json("POST", "/api/downloads/bad%20id", {"track": song})[0], 400)
        self.assertEqual(self.json("POST", f"/api/downloads/{song['id']}", {"track": track(2)})[0], 400)
        self.assertEqual(self.json("POST", f"/api/downloads/{song['id']}", {"track": {"id": "../bad", "title": "bad"}})[0], 400)
        self.assertEqual(self.json("POST", "/api/downloads/badid123", {"track": {"id": "badid123", "title": "Bad"}})[0], 502)
        self.assertEqual(self.json("DELETE", "/api/downloads/bad%20id")[0], 400)
        self.assertEqual(self.json("DELETE", "/api/downloads/unknown1234")[2]["removed"], False)
        status, _, data = self.json("GET", "/api/downloads")
        self.assertEqual((status, data["downloads"]), (200, []))
        status, _, data = self.json("GET", "/api/downloads/nope")
        self.assertEqual(status, 404)

    # ── Server sign-in sessions ──────────────────────────────────────────────
    @staticmethod
    def _session_token(headers: dict) -> str:
        raw = headers.get("set-cookie") or ""
        first = raw.split(";", 1)[0]
        return first.split("=", 1)[1] if "=" in first else ""

    def test_auth_register_login_two_devices_share_account(self) -> None:
        status, headers, data = self.json("POST", "/api/auth/register", {"name": "Mia", "password": "secret123"})
        self.assertEqual(status, 201)
        mia = data["account"]
        self.assertEqual(mia["name"], "Mia")
        self.assertTrue(mia["hasPassword"])
        self.assertNotIn("passwordHash", mia)
        cookie_header = headers.get("set-cookie") or ""
        self.assertIn("musify_session=", cookie_header)
        self.assertIn("HttpOnly", cookie_header)
        self.assertIn("SameSite=Lax", cookie_header)
        self.assertIn("Max-Age=", cookie_header)
        desktop_token = self._session_token(headers)
        self.assertTrue(desktop_token)
        desktop = {"Cookie": f"musify_session={desktop_token}"}

        status, _, session = self.json("GET", "/api/auth/session", headers=desktop)
        self.assertEqual((status, session["authenticated"], session["account"]["id"]), (200, True, mia["id"]))

        # Desktop signs in, then the mobile signs in separately and stays signed in too.
        song = track(1)
        self.assertEqual(self.json("POST", "/api/library/like", {"track": song}, headers=desktop)[0], 200)
        status, mobile_headers, mobile_data = self.json("POST", "/api/auth/login", {"name": "mia", "password": "secret123"})
        self.assertEqual(status, 200)
        self.assertEqual(mobile_data["account"]["id"], mia["id"])
        mobile_token = self._session_token(mobile_headers)
        self.assertTrue(mobile_token)
        self.assertNotEqual(desktop_token, mobile_token)
        mobile = {"Cookie": f"musify_session={mobile_token}"}

        # Both devices read the same server library; the default account stays separate.
        for headers_for_device in (desktop, mobile):
            status, _, library = self.json("GET", "/api/library", headers=headers_for_device)
            self.assertEqual(status, 200)
            self.assertEqual([t["id"] for t in library["liked"]], [song["id"]])
        status, _, default_library = self.json("GET", "/api/library")
        self.assertEqual(default_library["liked"], [])

        # The X-Musify-Session header (used by the CLI) works without a cookie.
        status, _, header_library = self.json("GET", "/api/library", headers={"X-Musify-Session": mobile_token})
        self.assertEqual((status, [t["id"] for t in header_library["liked"]]), (200, [song["id"]]))

        # A downloaded song streams from the signed-in account without ?account=.
        status, _, _ = self.json("POST", f"/api/downloads/{song['id']}", {"track": song}, headers=desktop)
        self.assertEqual(status, 200)
        self.audio.upstream_calls.clear()
        status, _, body = self.request("GET", f"/api/stream/{song['id']}", headers=mobile)
        self.assertEqual((status, body), (200, FakeAudio.body))
        self.assertEqual(self.audio.upstream_calls, [])

        self.assertEqual(self.json("POST", "/api/auth/login", {"name": "Mia", "password": "wrong"})[0], 401)
        self.assertEqual(self.json("POST", "/api/auth/login", {"name": "Nobody", "password": "secret123"})[0], 401)
        self.assertEqual(self.json("POST", "/api/auth/register", {"name": "Mia", "password": "secret123"})[0], 400)
        self.assertEqual(self.json("POST", "/api/auth/register", {"name": "Short", "password": "abc"})[0], 400)

    def test_auth_password_logout_legacy_and_delete_session(self) -> None:
        status, headers, data = self.json("POST", "/api/auth/register", {"name": "Leo", "password": "firstpass"})
        self.assertEqual(status, 201)
        leo_id = data["account"]["id"]
        desktop_token = self._session_token(headers)
        desktop = {"Cookie": f"musify_session={desktop_token}"}

        # Password change needs the current password and keeps other devices signed in.
        status, _, _ = self.json("POST", "/api/auth/login", {"name": "Leo", "password": "firstpass"})
        status, mobile_headers, _ = self.json("POST", "/api/auth/login", {"name": "Leo", "password": "firstpass"})
        self.assertEqual(status, 200)
        mobile_token = self._session_token(mobile_headers)
        mobile = {"Cookie": f"musify_session={mobile_token}"}
        self.assertEqual(self.json("POST", "/api/auth/password", {"currentPassword": "wrong", "newPassword": "secondpass"}, headers=desktop)[0], 403)
        self.assertEqual(self.json("POST", "/api/auth/password", {"currentPassword": "firstpass", "newPassword": "abc"}, headers=desktop)[0], 400)
        status, _, changed = self.json("POST", "/api/auth/password", {"currentPassword": "firstpass", "newPassword": "secondpass"}, headers=desktop)
        self.assertEqual((status, changed["account"]["hasPassword"]), (200, True))
        self.assertEqual(self.json("POST", "/api/auth/login", {"name": "Leo", "password": "firstpass"})[0], 401)
        self.assertEqual(self.json("POST", "/api/auth/login", {"name": "Leo", "password": "secondpass"})[0], 200)
        self.assertEqual(self.json("GET", "/api/library", headers=mobile)[0], 200)

        # Signing out one device does not sign out the other.
        status, logout_headers, logged_out = self.json("POST", "/api/auth/logout", headers=desktop)
        self.assertEqual((status, logged_out["ok"]), (200, True))
        self.assertIn("Max-Age=0", logout_headers.get("set-cookie") or "")
        self.assertEqual(self.json("GET", "/api/library", headers=desktop)[0], 401)
        status, _, old_session = self.json("GET", "/api/auth/session", headers=desktop)
        self.assertEqual((status, old_session["authenticated"]), (200, False))
        self.assertEqual(self.json("GET", "/api/library", headers=mobile)[0], 200)

        # The old passwordless default account can sign in with no password,
        # or set its first password on the first sign-in.
        status, _, open_session = self.json("POST", "/api/auth/login", {"name": "You", "password": ""})
        self.assertEqual((status, open_session["authenticated"], open_session["account"]["hasPassword"]), (200, True, False))
        status, _, locked = self.json("POST", "/api/auth/login", {"name": "You", "password": "lockpass"})
        self.assertEqual((status, locked["account"]["hasPassword"]), (200, True))
        self.assertEqual(self.json("POST", "/api/auth/login", {"name": "You", "password": ""})[0], 401)
        self.assertEqual(self.json("POST", "/api/auth/login", {"name": "You", "password": "lockpass"})[0], 200)

        # Deleting an account removes its sessions everywhere.
        self.assertEqual(self.json("DELETE", f"/api/accounts/{leo_id}")[0], 200)
        self.assertEqual(self.json("GET", "/api/library", headers=mobile)[0], 401)
        status, _, gone = self.json("GET", "/api/auth/session", headers=mobile)
        self.assertEqual((status, gone["authenticated"]), (200, False))
        self.assertEqual(self.json("GET", "/api/auth/session")[2]["authenticated"], False)


if __name__ == "__main__":
    unittest.main()
