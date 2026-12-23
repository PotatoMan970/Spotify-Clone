"""Run the Python lyrics lookup for the Rust server.

The Rust server sends one JSON object on stdin and reads the lyrics JSON on
stdout. This keeps one lyrics chain for both the Python and Rust servers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from musify.lyrics import LyricsService


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    video_id = str(payload.get("video_id") or "")
    try:
        result = LyricsService().get(
            video_id,
            title=str(payload.get("title") or ""),
            artist=str(payload.get("artist") or ""),
            duration=payload.get("duration") or 0,
        )
    except Exception:
        result = {
            "videoId": video_id,
            "lines": [],
            "plain": "",
            "source": None,
            "provider": None,
            "hasTimestamps": False,
        }
    sys.stdout.write(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
