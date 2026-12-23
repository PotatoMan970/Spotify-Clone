from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from musify import downloads as downloads_module
from musify.audio import AudioChain, AudioError, ResolvedStream, TransportResponse
from musify.downloads import DownloadError, DownloadManager


class FakeAudio:
    def __init__(self, body: bytes | None = None) -> None:
        self.body = body if body is not None else bytes(range(100))
        self.resolve_calls: list[str] = []
        self.upstream_calls: list[tuple[str, str | None]] = []

    def resolve(self, video_id: str) -> ResolvedStream:
        self.resolve_calls.append(video_id)
        if video_id == "badid123":
            raise AudioError("no playable audio format")
        mime = "audio/webm" if video_id == "webmvid1234" else "audio/mp4"
        return ResolvedStream(video_id=video_id, url="https://cdn.example/a", mime_type=mime, client="fake")

    def open_upstream(self, stream: ResolvedStream, range_header: str | None = None) -> TransportResponse:
        self.upstream_calls.append((stream.video_id, range_header))
        return TransportResponse(200, {
            "content-length": str(len(self.body)), "content-type": stream.mime_type, "accept-ranges": "bytes",
        }, body=self.body)


def track(video_id: str = "vid00000001", title: str = "Song 1") -> dict:
    return {
        "id": video_id, "title": title, "artist": "Daft Punk", "duration": 215,
        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg",
    }


class DownloadManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "accounts"
        self.manager = DownloadManager(self.root)
        self.audio = FakeAudio()

    def test_download_saves_file_and_metadata(self) -> None:
        saved = self.manager.download("default", track(), self.audio)
        self.assertTrue(saved["downloaded"])
        self.assertEqual(saved["id"], "vid00000001")
        self.assertEqual(saved["title"], "Song 1")
        self.assertEqual(saved["size"], 100)
        self.assertTrue(saved["downloadedAt"])
        self.assertEqual(self.audio.resolve_calls, ["vid00000001"])
        self.assertEqual(self.audio.upstream_calls, [("vid00000001", "bytes=0-1048575")])

        directory = self.root / "default" / "downloads"
        audio_file = directory / "vid00000001.m4a"
        self.assertTrue(audio_file.is_file())
        self.assertEqual(audio_file.read_bytes(), bytes(range(100)))
        self.assertTrue((directory / "downloads.json").is_file())
        self.assertEqual([p.name for p in directory.glob("*.part")], [])

        local = self.manager.local_file("default", "vid00000001")
        self.assertEqual(local["path"], audio_file)
        self.assertEqual(local["mimeType"], "audio/mp4")
        self.assertEqual(local["size"], 100)

        listed = self.manager.list("default")
        self.assertEqual([t["id"] for t in listed], ["vid00000001"])
        self.assertTrue(listed[0]["downloaded"])
        self.assertEqual(self.manager.get("default", "vid00000001")["size"], 100)
        self.assertIsNone(self.manager.get("default", "missing1234"))
        self.assertIsNone(self.manager.local_file("default", "bad id"))

    def test_duplicate_download_does_not_refetch(self) -> None:
        self.manager.download("default", track(), self.audio)
        again = self.manager.download("default", track(title="Updated title"), self.audio)
        self.assertEqual(again["id"], "vid00000001")
        self.assertEqual(self.audio.resolve_calls, ["vid00000001"])

    def test_accounts_are_isolated(self) -> None:
        self.manager.download("default", track(), self.audio)
        self.assertEqual(self.manager.list("mia"), [])
        self.assertIsNone(self.manager.local_file("mia", "vid00000001"))
        self.assertIsNone(self.manager.get("mia", "vid00000001"))

        self.manager.download("mia", track(title="Mia song"), self.audio)
        self.assertEqual(len(self.manager.list("mia")), 1)
        self.assertEqual(len(self.manager.list("default")), 1)
        self.assertTrue((self.root / "default" / "downloads" / "vid00000001.m4a").is_file())
        self.assertTrue((self.root / "mia" / "downloads" / "vid00000001.m4a").is_file())

    def test_extension_follows_mime_type(self) -> None:
        saved = self.manager.download("default", track("webmvid1234"), self.audio)
        self.assertEqual(saved["size"], 100)
        self.assertTrue((self.root / "default" / "downloads" / "webmvid1234.webm").is_file())
        self.assertEqual(self.manager.local_file("default", "webmvid1234")["mimeType"], "audio/webm")

    def test_delete_removes_file_and_index_entry(self) -> None:
        self.manager.download("default", track(), self.audio)
        self.assertTrue(self.manager.delete("default", "vid00000001"))
        self.assertFalse((self.root / "default" / "downloads" / "vid00000001.m4a").exists())
        self.assertEqual(self.manager.list("default"), [])
        self.assertFalse(self.manager.delete("default", "vid00000001"))
        with self.assertRaises(ValueError):
            self.manager.delete("default", "bad id")
        with self.assertRaises(ValueError):
            self.manager.download("default", {"id": "../bad", "title": "bad"}, self.audio)

    def test_ranged_chunk_download(self) -> None:
        class RangeAudio(FakeAudio):
            def open_upstream(self, stream, range_header=None):
                self.upstream_calls.append((stream.video_id, range_header))
                body = self.body
                if not range_header:
                    return TransportResponse(200, {"content-length": str(len(body)), "content-type": stream.mime_type}, body=body)
                match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else len(body) - 1
                end = min(end, len(body) - 1)
                chunk = body[start : end + 1]
                return TransportResponse(206, {
                    "content-length": str(len(chunk)),
                    "content-range": f"bytes {start}-{end}/{len(body)}",
                    "content-type": stream.mime_type,
                }, body=chunk)

        original = downloads_module.DOWNLOAD_CHUNK
        downloads_module.DOWNLOAD_CHUNK = 40
        self.addCleanup(setattr, downloads_module, "DOWNLOAD_CHUNK", original)
        audio = RangeAudio()
        saved = self.manager.download("default", track(), audio)
        self.assertEqual(saved["size"], 100)
        self.assertEqual(audio.resolve_calls, ["vid00000001"])
        self.assertEqual(audio.upstream_calls, [
            ("vid00000001", "bytes=0-39"),
            ("vid00000001", "bytes=40-79"),
            ("vid00000001", "bytes=80-99"),
        ])
        self.assertEqual((self.root / "default" / "downloads" / "vid00000001.m4a").read_bytes(), bytes(range(100)))

    def test_audio_failure_leaves_no_partial_file(self) -> None:
        with self.assertRaises(AudioError):
            self.manager.download("default", track("badid123"), self.audio)
        self.assertEqual(self.manager.list("default"), [])
        directory = self.root / "default" / "downloads"
        if directory.exists():
            self.assertEqual(list(directory.glob("*")), [])

    def test_empty_audio_is_rejected(self) -> None:
        audio = FakeAudio(body=b"")
        with self.assertRaises(DownloadError):
            self.manager.download("default", track(), audio)
        self.assertEqual(self.manager.list("default"), [])
        directory = self.root / "default" / "downloads"
        self.assertEqual([p.name for p in directory.glob("*")] if directory.exists() else [], [])

    def test_size_limit_is_enforced(self) -> None:
        original = downloads_module.MAX_DOWNLOAD_BYTES
        downloads_module.MAX_DOWNLOAD_BYTES = 50
        self.addCleanup(setattr, downloads_module, "MAX_DOWNLOAD_BYTES", original)
        with self.assertRaises(DownloadError):
            self.manager.download("default", track(), self.audio)
        self.assertEqual(self.manager.list("default"), [])
        directory = self.root / "default" / "downloads"
        self.assertEqual([p.name for p in directory.glob("*")] if directory.exists() else [], [])

    def test_missing_file_is_pruned_from_listing(self) -> None:
        self.manager.download("default", track(), self.audio)
        audio_file = self.root / "default" / "downloads" / "vid00000001.m4a"
        audio_file.unlink()
        self.assertEqual(self.manager.list("default"), [])
        self.assertIsNone(self.manager.local_file("default", "vid00000001"))

    def test_real_audio_chain_type_is_accepted(self) -> None:
        # DownloadManager only needs resolve/open_upstream, shared with AudioChain.
        self.assertTrue(callable(getattr(AudioChain, "resolve", None)))
        self.assertTrue(callable(getattr(AudioChain, "open_upstream", None)))


if __name__ == "__main__":
    unittest.main()
