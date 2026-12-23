#!/usr/bin/env python3
"""Start the Musify website: `python run.py` then open http://127.0.0.1:8123."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from musify.config import Config
from musify.server import create_server


def main() -> int:
    parser = argparse.ArgumentParser(description="Musify - a Spotify-style player with YouTube Music as the catalogue")
    parser.add_argument("--host", default=None, help="address to listen on (default: 127.0.0.1; use 0.0.0.0 for phones on your network)")
    parser.add_argument("--port", type=int, default=None, help="port to listen on (default: 8123)")
    parser.add_argument("--data-dir", default=None, help="where state.json is kept (default: ./data)")
    parser.add_argument("--cert", default=None, help="TLS certificate file (enables HTTPS; needed for installable PWA on phones)")
    parser.add_argument("--key", default=None, help="TLS private key file for --cert")
    args = parser.parse_args()

    base = Config.from_env()
    cert = Path(args.cert).expanduser() if args.cert else base.certfile
    key = Path(args.key).expanduser() if args.key else base.keyfile
    config = Config(
        static_dir=base.static_dir,
        data_dir=Path(args.data_dir).expanduser() if args.data_dir else base.data_dir,
        host=args.host or base.host,
        port=args.port if args.port is not None else base.port,
        country=base.country,
        language=base.language,
        stream_cache_seconds=base.stream_cache_seconds,
        certfile=cert,
        keyfile=key,
    )
    config.data_dir.mkdir(parents=True, exist_ok=True)
    try:
        server = create_server(config)
    except (OSError, ValueError) as exc:
        print(f"Could not start on {config.host}:{config.port}: {exc}", file=sys.stderr)
        return 1
    scheme = "https" if (config.certfile and config.keyfile) else "http"
    url = f"{scheme}://{config.host}:{config.port}"
    print(f"Musify is running at {url}")
    print(f"Profiles folder: {config.data_dir / 'accounts'}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Musify.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
