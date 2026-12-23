from __future__ import annotations

import json
import unittest

from musify.audio import (
    API,
    PROBE_AT,
    AudioChain,
    AudioError,
    ClientProfile,
    InnertubeResolver,
    TransportResponse,
    expire_param,
    pick_audio,
)

VIDEO = "dQw4w9WgXcQ"


def player_answer(formats=None, *, video_id=VIDEO, status="OK", reason=None) -> dict:
    if formats is None:
        formats = [
            {"itag": 140, "mimeType": 'audio/mp4; codecs="mp4a.40.2"', "bitrate": 128000,
             "url": "https://cdn.example/audio-aac?expire=2000000000&x=1", "contentLength": "900000"},
            {"itag": 251, "mimeType": 'audio/webm; codecs="opus"', "bitrate": 160000,
             "url": "https://cdn.example/audio-opus?expire=2000000000", "contentLength": "950000"},
        ]
    return {
        "playabilityStatus": {"status": status, **({"reason": reason} if reason else {})},
        "videoDetails": {"videoId": video_id},
        "streamingData": {"adaptiveFormats": formats},
    }


class FakeTransport:
    """Stands in for UrllibTransport. Records every call and answers by URL."""

    def __init__(self, *, answer=None, probe_status=206, visitor="VISITOR-123", player_status=200):
        self.answer = answer or player_answer()
        self.probe_status = probe_status
        self.visitor = visitor
        self.player_status = player_status
        self.posts: list[tuple[str, dict, dict]] = []
        self.gets: list[tuple[str, dict]] = []
        self.player_hook = None

    def post_json(self, url, headers, payload, timeout=15):
        self.posts.append((url, headers, payload))
        if "visitor_id" in url:
            if self.visitor is None:
                return 500, b""
            return 200, json.dumps({"responseContext": {"visitorData": self.visitor}}).encode()
        if "/player" in url:
            if self.player_hook is not None:
                return self.player_hook(payload.get("videoId"), headers, payload)
            return self.player_status, json.dumps(self.answer).encode()
        raise AssertionError(f"unexpected POST {url}")

    def open(self, url, headers, timeout=20):
        self.gets.append((url, headers))
        return TransportResponse(self.probe_status, {"content-type": "audio/mp4"}, body=b"")

    def player_posts(self):
        return [p for p in self.posts if "/player" in p[0]]

    def visitor_posts(self):
        return [p for p in self.posts if "visitor_id" in p[0]]


class PickAudioTests(unittest.TestCase):
    def test_prefers_aac_by_default(self) -> None:
        stream = pick_audio(player_answer(), client="visionos-1.03")
        self.assertEqual(stream.itag, 140)
        self.assertEqual(stream.mime_type, "audio/mp4")
        self.assertEqual(stream.video_id, VIDEO)
        self.assertEqual(stream.client, "visionos-1.03")
        self.assertEqual(stream.content_length, 900_000)
        self.assertEqual(stream.expires_at, 2_000_000_000_000)
        self.assertEqual(stream.bitrate, 128_000)

    def test_prefer_opus_and_max_kbps(self) -> None:
        self.assertEqual(pick_audio(player_answer(), prefer="opus").itag, 251)
        self.assertEqual(pick_audio(player_answer(), max_kbps=130).itag, 140)
        with self.assertRaises(AudioError):
            pick_audio(player_answer(), max_kbps=100)

    def test_ignores_drc_and_non_default_tracks_and_video(self) -> None:
        formats = [
            {"itag": 137, "mimeType": "video/mp4", "bitrate": 4000000, "url": "https://cdn/video"},
            {"itag": 250, "mimeType": "audio/webm", "bitrate": 70000, "url": "https://cdn/drc", "isDrc": True},
            {"itag": 249, "mimeType": "audio/webm", "bitrate": 50000, "url": "https://cdn/alt",
             "audioTrack": {"audioIsDefault": False}},
            {"itag": 140, "mimeType": "audio/mp4", "bitrate": 128000, "url": "https://cdn/good"},
            {"itag": 252, "mimeType": "audio/webm", "bitrate": 999999, "url": None},
        ]
        stream = pick_audio(player_answer(formats))
        self.assertEqual(stream.itag, 140)
        self.assertIsNone(stream.content_length)
        self.assertIsNone(stream.expires_at)

    def test_playability_errors(self) -> None:
        with self.assertRaises(AudioError) as ctx:
            pick_audio(player_answer(status="UNPLAYABLE", reason="Video unavailable"))
        self.assertIn("UNPLAYABLE", str(ctx.exception))
        self.assertIn("Video unavailable", str(ctx.exception))
        with self.assertRaises(AudioError):
            pick_audio(player_answer([]))
        with self.assertRaises(AudioError):
            pick_audio({})

    def test_expire_param_validation(self) -> None:
        self.assertEqual(expire_param("https://x/y?expire=123&a=b"), 123000)
        self.assertIsNone(expire_param("https://x/y?a=b"))
        self.assertIsNone(expire_param("https://x/y?expire=nope"))
        self.assertIsNone(expire_param("not a url"))


class InnertubeResolverTests(unittest.TestCase):
    def test_resolve_uses_visitor_and_first_profile(self) -> None:
        transport = FakeTransport()
        resolver = InnertubeResolver(transport=transport)
        stream = resolver.resolve(VIDEO)
        self.assertEqual((stream.itag, stream.client, stream.mime_type), (140, "visionos-1.03", "audio/mp4"))
        self.assertIn("com.google.visionosyoutube/1.03", stream.headers["User-Agent"])
        self.assertEqual(len(transport.visitor_posts()), 1)
        visitor_headers = transport.visitor_posts()[0][1]
        self.assertEqual(visitor_headers["X-YouTube-Client-Name"], "101")
        self.assertEqual(visitor_headers["X-YouTube-Client-Version"], "1.03")
        player_url, headers, payload = transport.player_posts()[0]
        self.assertEqual(player_url, f"{API}/player?prettyPrint=false")
        self.assertEqual(headers["X-Goog-Visitor-Id"], "VISITOR-123")
        self.assertEqual(headers["X-YouTube-Client-Name"], "101")
        self.assertEqual(payload["videoId"], VIDEO)
        self.assertEqual(payload["context"]["client"]["visitorData"], "VISITOR-123")
        self.assertEqual(payload["context"]["client"]["clientName"], "VISIONOS")
        self.assertEqual(payload["context"]["client"]["osName"], "visionOS")
        # The CDN is not probed for a stream smaller than 1.2 MB.
        self.assertEqual(transport.gets, [])
        # A second resolution reuses the cached visitor.
        resolver.resolve(VIDEO)
        self.assertEqual(len(transport.visitor_posts()), 1)

    def test_probe_runs_for_large_streams(self) -> None:
        formats = [{"itag": 140, "mimeType": "audio/mp4", "bitrate": 128000, "url": "https://cdn.example/a",
                    "contentLength": PROBE_AT + 500}]
        transport = FakeTransport(answer=player_answer(formats))
        stream = InnertubeResolver(transport=transport).resolve(VIDEO)
        self.assertEqual(stream.itag, 140)
        self.assertEqual(len(transport.gets), 1)
        url, headers = transport.gets[0]
        self.assertEqual(url, "https://cdn.example/a")
        self.assertEqual(headers["Range"], f"bytes={PROBE_AT}-{PROBE_AT}")

    def test_cut_stream_resets_visitor_and_fails_after_retries(self) -> None:
        formats = [{"itag": 140, "mimeType": "audio/mp4", "bitrate": 128000, "url": "https://cdn.example/a",
                    "contentLength": PROBE_AT + 500}]
        transport = FakeTransport(answer=player_answer(formats), probe_status=403)
        resolver = InnertubeResolver(transport=transport)
        with self.assertRaises(AudioError) as ctx:
            resolver.resolve(VIDEO)
        self.assertIn("past 1 MB", str(ctx.exception))
        self.assertEqual(len(transport.gets), 3)
        self.assertEqual(len(transport.visitor_posts()), 3)  # a fresh visitor for each attempt

    def test_falls_back_to_second_profile(self) -> None:
        transport = FakeTransport()
        seen: list[str] = []

        def hook(video_id, headers, payload):
            seen.append(headers["X-YouTube-Client-Version"])
            if headers["X-YouTube-Client-Version"] == "1.03":
                return 200, json.dumps(player_answer(status="ERROR", reason="nope")).encode()
            return 200, json.dumps(player_answer(video_id=video_id)).encode()

        transport.player_hook = hook
        resolver = InnertubeResolver(transport=transport)
        stream = resolver.resolve(VIDEO)
        self.assertEqual(stream.client, "visionos-1.02")
        self.assertEqual(seen, ["1.03", "1.02"])
        # The last good profile is tried first next time, so 1.03 is not asked again.
        resolver.resolve(VIDEO)
        self.assertEqual(seen, ["1.03", "1.02", "1.02"])

    def test_login_required_renews_visitor_once_then_gives_up(self) -> None:
        transport = FakeTransport(answer=player_answer(status="LOGIN_REQUIRED", reason="Sign in"))
        resolver = InnertubeResolver(transport=transport)
        with self.assertRaises(AudioError) as ctx:
            resolver.resolve(VIDEO)
        self.assertIn("sign-in", str(ctx.exception))
        self.assertEqual(len(transport.player_posts()), 4)  # 2 profiles x 2 attempts
        self.assertEqual(len(transport.visitor_posts()), 2)

    def test_http_429_stops_immediately(self) -> None:
        transport = FakeTransport(player_status=429)
        with self.assertRaises(AudioError) as ctx:
            InnertubeResolver(transport=transport).resolve(VIDEO)
        self.assertIn("rate limiting", str(ctx.exception))
        self.assertEqual(len(transport.player_posts()), 1)

    def test_non_200_profile_falls_through(self) -> None:
        transport = FakeTransport()
        calls = {"n": 0}

        def hook(video_id, headers, payload):
            calls["n"] += 1
            if calls["n"] == 1:
                return 503, b""
            return 200, json.dumps(player_answer()).encode()

        transport.player_hook = hook
        stream = InnertubeResolver(transport=transport).resolve(VIDEO)
        self.assertEqual(stream.client, "visionos-1.02")

    def test_invalid_json_is_reported(self) -> None:
        transport = FakeTransport()
        transport.player_hook = lambda video_id, headers, payload: (200, b"<html>")
        with self.assertRaises(AudioError):
            InnertubeResolver(transport=transport).resolve(VIDEO)

    def test_transport_failure_is_wrapped(self) -> None:
        class Broken(FakeTransport):
            def post_json(self, url, headers, payload, timeout=15):
                if "visitor_id" in url:
                    return 500, b""
                raise OSError("network down")

        with self.assertRaises(AudioError) as ctx:
            InnertubeResolver(transport=Broken()).resolve(VIDEO)
        self.assertIn("not reachable", str(ctx.exception))

    def test_custom_profile_list(self) -> None:
        profile = ClientProfile(key="custom", client_name="WEB", client_id=1, client_version="2.0", user_agent="TestAgent")
        transport = FakeTransport()
        stream = InnertubeResolver(transport=transport, clients=(profile,)).resolve(VIDEO)
        self.assertEqual(stream.client, "custom")
        self.assertEqual(stream.headers["User-Agent"], "TestAgent")
        self.assertEqual(transport.player_posts()[0][1]["X-YouTube-Client-Name"], "1")


class FakeResolver:
    def __init__(self, name: str, result):
        self.name = name
        self.result = result
        self.calls: list[str] = []

    def resolve(self, video_id: str):
        self.calls.append(video_id)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeUpstream:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.responses: list[TransportResponse] = []

    def open(self, url, headers, timeout=20):
        self.calls.append((url, dict(headers)))
        if self.responses:
            return self.responses.pop(0)
        return TransportResponse(200, {"content-length": "4", "content-type": "audio/mp4"}, body=b"data")


class ChainTests(unittest.TestCase):
    def test_falls_back_and_caches(self) -> None:
        good = {"video_id": VIDEO, "url": "https://cdn/1", "mime_type": "audio/mp4", "client": "x"}
        from musify.audio import ResolvedStream

        resolved = ResolvedStream(**good)
        first = FakeResolver("first", AudioError("nope"))
        second = FakeResolver("second", resolved)
        chain = AudioChain(resolvers=[first, second])
        self.assertIs(chain.resolve(VIDEO), resolved)
        self.assertEqual(first.calls, [VIDEO])
        self.assertEqual(second.calls, [VIDEO])
        # Cached: no resolver is asked again.
        self.assertIs(chain.resolve(VIDEO), resolved)
        self.assertEqual(second.calls, [VIDEO])
        # force bypasses the cache.
        self.assertIs(chain.resolve(VIDEO, force=True), resolved)
        self.assertEqual(second.calls, [VIDEO, VIDEO])
        chain.invalidate(VIDEO)
        self.assertIs(chain.resolve(VIDEO), resolved)
        self.assertEqual(second.calls, [VIDEO, VIDEO, VIDEO])

    def test_all_resolvers_fail_with_joined_reasons(self) -> None:
        chain = AudioChain(resolvers=[FakeResolver("a", AudioError("bad a")), FakeResolver("b", RuntimeError("bad b"))])
        with self.assertRaises(AudioError) as ctx:
            chain.resolve(VIDEO)
        message = str(ctx.exception)
        self.assertIn("a: bad a", message)
        self.assertIn("b: bad b", message)

    def test_invalid_id_is_rejected_before_resolvers(self) -> None:
        resolver = FakeResolver("a", AudioError("x"))
        chain = AudioChain(resolvers=[resolver])
        for bad in ("", "short", "../bad", "has space", "a" * 30):
            with self.assertRaises(AudioError):
                chain.resolve(bad)
        self.assertEqual(resolver.calls, [])

    def test_open_upstream_passes_range_and_returns_response(self) -> None:
        from musify.audio import ResolvedStream

        stream = ResolvedStream(video_id=VIDEO, url="https://cdn/1", mime_type="audio/mp4", client="x",
                                headers={"User-Agent": "Agent"})
        upstream = FakeUpstream()
        chain = AudioChain(resolvers=[FakeResolver("a", stream)], transport=upstream)
        response = chain.open_upstream(stream, "bytes=100-199")
        self.assertEqual(response.status, 200)
        url, headers = upstream.calls[0]
        self.assertEqual(url, "https://cdn/1")
        self.assertEqual(headers, {"User-Agent": "Agent", "Range": "bytes=100-199"})
        # Without headers a default User-Agent is added.
        upstream.calls.clear()
        chain.open_upstream(ResolvedStream(video_id=VIDEO, url="https://cdn/2", mime_type="audio/mp4", client="x"))
        self.assertIn("User-Agent", upstream.calls[0][1])
        self.assertNotIn("Range", upstream.calls[0][1])

    def test_open_upstream_renews_expired_url(self) -> None:
        from musify.audio import ResolvedStream

        old = ResolvedStream(video_id=VIDEO, url="https://cdn/old", mime_type="audio/mp4", client="x")
        new = ResolvedStream(video_id=VIDEO, url="https://cdn/new", mime_type="audio/mp4", client="x")
        resolver = FakeResolver("a", old)
        calls = {"n": 0}

        def resolve(video_id: str):
            calls["n"] += 1
            resolver.calls.append(video_id)
            return old if calls["n"] == 1 else new

        resolver.resolve = resolve  # type: ignore[method-assign]
        upstream = FakeUpstream()
        upstream.responses = [TransportResponse(403, {}, body=b""), TransportResponse(206, {"content-length": "2"}, body=b"ok")]
        chain = AudioChain(resolvers=[resolver], transport=upstream)
        stream = chain.resolve(VIDEO)
        response = chain.open_upstream(stream)
        self.assertEqual(response.status, 206)
        self.assertEqual([call[0] for call in upstream.calls], ["https://cdn/old", "https://cdn/new"])
        self.assertEqual(calls["n"], 2)
        # The renewed stream is cached now.
        self.assertIs(chain.resolve(VIDEO), new)

    def test_open_upstream_renewal_failure_and_http_errors(self) -> None:
        from musify.audio import ResolvedStream

        stream = ResolvedStream(video_id=VIDEO, url="https://cdn/old", mime_type="audio/mp4", client="x")
        upstream = FakeUpstream()
        upstream.responses = [TransportResponse(403, {}, body=b"")]
        chain = AudioChain(resolvers=[FakeResolver("a", AudioError("dead"))], transport=upstream)
        with self.assertRaises(AudioError) as ctx:
            chain.open_upstream(stream)
        self.assertIn("could not be renewed", str(ctx.exception))

        chain = AudioChain(resolvers=[FakeResolver("a", stream)], transport=FakeUpstream())
        upstream = FakeUpstream()
        upstream.responses = [TransportResponse(500, {}, body=b"")]
        chain.transport = upstream
        with self.assertRaises(AudioError) as ctx:
            chain.open_upstream(stream)
        self.assertIn("HTTP 500", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
