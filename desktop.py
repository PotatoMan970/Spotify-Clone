#!/usr/bin/env python3
"""Musify desktop app.

Starts the local Musify server in a background thread and opens the website in
a standalone Chromium app window (no tabs, no address bar). The frontend is the
same HTML/CSS/JS that the website uses, so there is only one UI to edit.

Usage:
    python desktop.py                # port 8123, app window
    python desktop.py --port 9000
    MUSIFY_BROWSER=/path/to/chrome python desktop.py
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from musify.config import Config
from musify.server import create_server


def is_musify_running(host: str, port: int) -> bool:
    """True when a Musify server already answers on this address."""
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    url = f"http://{probe_host}:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=1.2) as response:
            data = json.loads(response.read().decode("utf-8"))
            return bool(data.get("ok")) and data.get("app") == "Musify"
    except (OSError, ValueError, urllib.error.URLError):
        return False


def find_browser() -> str | None:
    """Return a Chromium-based browser path that can open an app window."""
    override = os.environ.get("MUSIFY_BROWSER")
    if override and Path(override).expanduser().is_file():
        return str(Path(override).expanduser())

    candidates: list[str] = []
    if sys.platform.startswith("win"):
        roots = [os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                 os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                 os.environ.get("LOCALAPPDATA", "")]
        relatives = [
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"BraveSoftware\Brave-Browser\Application\brave.exe",
            r"Chromium\Application\chrome.exe",
        ]
        for root in roots:
            if root:
                candidates.extend(str(Path(root) / rel) for rel in relatives)
    elif sys.platform == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ])
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)

    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def start_background_server(config: Config):
    """Start Musify in a daemon thread. Returns (server, thread) or (None, None) if one is already running."""
    if is_musify_running(config.host, config.port):
        return None, None
    config.data_dir.mkdir(parents=True, exist_ok=True)
    try:
        server = create_server(config)
    except OSError as exc:
        # The port may have been taken between the health check and the bind.
        if is_musify_running(config.host, config.port):
            return None, None
        raise SystemExit(f"Could not start Musify on {config.host}:{config.port}: {exc}")
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25}, name="musify-server", daemon=True)
    thread.start()
    return server, thread


def stop_server(server, thread) -> None:
    if server is None:
        return
    try:
        server.shutdown()
    except Exception:
        pass
    try:
        server.server_close()
    except Exception:
        pass
    if thread is not None:
        thread.join(timeout=3)


def main() -> int:
    parser = argparse.ArgumentParser(description="Musify desktop app: standalone window with the local server included")
    parser.add_argument("--host", default="127.0.0.1", help="address for the local server (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8123, help="port for the local server (default: 8123)")
    parser.add_argument("--data-dir", default=None, help="where profiles, downloads and the app profile live (default: ./data)")
    args = parser.parse_args()

    base = Config.from_env()
    data_dir = Path(args.data_dir).expanduser() if args.data_dir else base.data_dir
    config = Config(data_dir=data_dir, host=args.host, port=args.port, country=base.country, language=base.language)
    config.data_dir.mkdir(parents=True, exist_ok=True)

    server, thread = start_background_server(config)
    probe_host = "127.0.0.1" if config.host in ("0.0.0.0", "::", "") else config.host
    url = f"http://{probe_host}:{config.port}/"

    # Wait briefly for the first request to succeed.
    for _ in range(40):
        if is_musify_running(config.host, config.port):
            break
        time.sleep(0.1)
    else:
        stop_server(server, thread)
        print(f"Musify did not start at {url}", file=sys.stderr)
        return 1

    browser = find_browser()
    if not browser:
        print("No Chrome, Edge, Brave or Chromium was found for the app window.")
        print(f"Opening Musify in your default browser instead: {url}")
        print("Press Ctrl+C to stop the server.")
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nStopping Musify.")
        finally:
            stop_server(server, thread)
        return 0

    profile_dir = (config.data_dir / "desktop-profile").resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)
    command = [
        browser,
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--window-size=1400,900",
        "--no-first-run",
        "--no-default-browser-check",
        "--autoplay-policy=no-user-gesture-required",
        "--disable-features=Translate,MediaRouter",
        "--app-name=Musify",
    ]
    if sys.platform.startswith("linux"):
        command.append("--class=Musify")
    print(f"Opening Musify desktop window on port {config.port}")
    if server is None:
        print("Using the Musify server that is already running.")
    proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        print("\nStopping Musify.")
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        return 0
    finally:
        stop_server(server, thread)


if __name__ == "__main__":
    raise SystemExit(main())
