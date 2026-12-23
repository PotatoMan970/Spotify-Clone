"""Runtime paths and constants. Everything can be overridden for tests."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATIC = Path(__file__).resolve().parent / "static"


@dataclass(frozen=True)
class Config:
    static_dir: Path = DEFAULT_STATIC
    data_dir: Path = ROOT / "data"
    host: str = "127.0.0.1"
    port: int = 8123
    country: str = "US"
    language: str = "en"
    stream_cache_seconds: int = 600
    certfile: Path | None = None
    keyfile: Path | None = None

    @classmethod
    def from_env(cls) -> "Config":
        data_dir = Path(os.environ.get("MUSIFY_DATA_DIR", str(ROOT / "data"))).expanduser()
        return cls(
            static_dir=DEFAULT_STATIC,
            data_dir=data_dir,
            host=os.environ.get("MUSIFY_HOST", "127.0.0.1"),
            port=int(os.environ.get("MUSIFY_PORT", os.environ.get("PORT", "8123"))),
            country=os.environ.get("MUSIFY_COUNTRY", "US").upper(),
            language=os.environ.get("MUSIFY_LANGUAGE", "en"),
            certfile=Path(os.environ["MUSIFY_CERT"]).expanduser() if os.environ.get("MUSIFY_CERT") else None,
            keyfile=Path(os.environ["MUSIFY_KEY"]).expanduser() if os.environ.get("MUSIFY_KEY") else None,
        )

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state.json"
