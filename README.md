# Musify

A Spotify-style music player with **YouTube Music** as its catalogue, rewritten as a
Rust server with no external crates. The browser UI in `musify/static/` is the
same responsive app: desktop layout, mobile bottom navigation, safe-area support,
accounts, library and playlists, and synchronized listening jams (with host-only
listener removal).

The Rust backend is in `src/`:

- `src/server.rs` — standard-library HTTP server, static files, cookies, JSON API, audio relay
- `src/store.rs` — accounts, PBKDF2 passwords, sessions, library, playlists, player state
- `src/jams.rs` — in-memory jam rooms, owner controls, queue, clock and member cleanup
- `src/catalogue.rs` — YouTube Music catalogue and audio through `yt-dlp`
- `src/json.rs`, `src/crypto.rs`, `src/models.rs`, `src/error.rs` — JSON, SHA-256/HMAC/PBKDF2, models and errors

Existing `data/` accounts, password hashes, sessions and per-account `state.json`
files are read and written in the same format as before.

---

## Build and run

Build with Blaze from the project folder:

```bash
/home/jacob/.blaze/bin/blaze check .
/home/jacob/.blaze/bin/blaze build . --bin musify -o musify-bin
```

Start the server:

```bash
./musify-bin
```

Open **http://127.0.0.1:8123**.

Useful options:

| Option | What it does |
| --- | --- |
| `--port 8123` | Website port. Default is **8123**. `MUSIFY_PORT` or `PORT` also works. |
| `--host 0.0.0.0` | Listen on your local network so phones on the same Wi-Fi can open the site. Default is `127.0.0.1`. |
| `--data-dir PATH` | Where accounts, sessions and state are saved. Default is `./data`. |
| `--static-dir PATH` | Folder with the web UI. Default is `./musify/static`. |
| `--version`, `--help` | Print version or usage and exit. |

Catalogue and audio commands need `yt-dlp`. The server looks for `MUSIFY_YTDLP`,
then `.venv/bin/yt-dlp` in the project folder, then `yt-dlp` on `PATH`.
`yt-dlp` is already installed in `.venv/bin/yt-dlp` here.

`musify-bin` is gitignored. Python test tooling and the existing Python CLI client
(`cli.py`) are still in the repository; the CLI talks to the Rust server over the
same HTTP API.

---

## Accounts and data

- Accounts live in `data/accounts/accounts.json`; each account has its own
  `data/accounts/<id>/state.json`.
- Passwords use salted `pbkdf2_sha256$200000$<salt>$<digest>` hashes. New hashes
  and verification use the system OpenSSL `libcrypto` at runtime when available,
  with a pure-Rust fallback.
- Sign-in sessions live in `data/sessions.json`, keyed by SHA-256 of the random
  token. The browser uses the `musify_session` cookie (`HttpOnly`, `SameSite=Lax`,
  90 days). The CLI sends `X-Musify-Session`; local tools can send
  `X-Musify-Account`.
- On first run, a legacy `data/state.json` is moved into the first account
  (`default`, named **You**).
- Supported account actions: register, sign in with password or open legacy
  account, change/set password, sign out, rename, delete (not the last account),
  and up to 20 accounts with up to 20 sessions per account.
- Library data per account: liked songs, local playlists (create, rename, delete,
  add/remove/reorder tracks, search), saved albums, followed artists, recent
  plays, recent searches and the saved player queue/position.

## Music catalogue and playback

- `/api/search` searches YouTube Music through `yt-dlp`; song and video results
  play normally.
- `/api/radio/<videoId>` returns up to 25 related tracks from the YouTube mix.
- `/api/album/<id>`, `/api/yt/playlist/<id>` and `/api/artist/<id>` resolve via
  `yt-dlp` when YouTube exposes the collection. YouTube Music browse IDs that
  `yt-dlp` cannot open (some `MPRE…` album/artist IDs) return a readable error.
- Home shows local shortcuts, recent plays and playlists plus library summaries;
  YouTube home shelves, mood categories and rich search filters (albums, artists,
  playlists) are not available in this `yt-dlp`-only build. Lyrics return an empty
  lyrics payload rather than fetching a provider.
- `/api/stream/<videoId>` downloads the best audio with `yt-dlp` into
  `data/audio-cache/<videoId>.audio` on first request, then serves the file with
  HTTP Range support and the right audio MIME type. The browser never receives a
  YouTube URL.
- Offline-download UI and `/api/downloads` routes are intentionally not part of
  the current app.

## Jams

Jams are hosted in memory by the Rust server. Opening **Jam** in the sidebar or
mobile bottom bar lets you start a jam and share its 6-character code (unambiguous
uppercase letters and digits). Anyone can join, add songs and remove/reorder
upcoming songs; only the owner can play, pause, seek, go next/previous, jump to a
queue song, replace the queue, end the jam or remove a listener. The owner cannot
be removed, and a guest who is removed loses access immediately. Jam state uses
the same fields and clock behaviour as the previous implementation (`revision`,
`serverNow`, `position`, `members`, `queue`, `track`, `you`).

## PWA and mobile

The existing service worker, manifest and icons are served from `/static/`.
The mobile layout uses safe-area insets for the bottom navigation, top standalone
status area, overlays and player. To install as a PWA on a phone over a local
network, put a TLS reverse proxy (for example Caddy) in front of the Rust server;
the built-in server itself speaks HTTP.

## Main API routes

| Route | Purpose |
| --- | --- |
| `GET /api/health` | Server status |
| `GET/POST /api/auth/session`, `/register`, `/login`, `/logout`, `/password` | Sign-in and password management |
| `GET/POST /api/accounts`, `PUT/DELETE /api/accounts/<id>` | Account records |
| `GET /api/home` | Local library summaries for the active account |
| `GET /api/search?q=&filter=`, `/api/suggestions?q=` | Catalogue search and suggestions |
| `GET /api/browse?params=&title=` | Category placeholder (empty list) |
| `GET /api/album/<id>`, `/api/artist/<id>`, `/api/yt/playlist/<id>`, `/api/radio/<id>`, `/api/lyrics/<id>` | Catalogue details |
| `GET /api/stream/<videoId>` | Cached audio with Range support |
| `GET/PUT/POST /api/state` | Saved player state |
| `GET /api/library`, `/api/library/search?q=` | Library snapshot and local search |
| `POST /api/library/like`, `/albums`, `/artists`, `/recent` | Library toggles and recent plays |
| `POST/PUT/DELETE /api/library/playlists...` | Playlist create, edit, add, remove, reorder |
| `POST/DELETE /api/search/recent` | Recent searches |
| `POST /api/jams`, `POST /api/jams/<code>/join` | Start or join a jam |
| `GET/DELETE /api/jams/<code>` | Read or end a jam |
| `POST /api/jams/<code>/queue...` | Add, replace, remove or move queue tracks |
| `POST /api/jams/<code>/play`, `/pause`, `/seek`, `/next`, `/prev`, `/jump` | Owner playback controls |
| `POST /api/jams/<code>/leave`, `/end`, `/kick` | Leave, end or remove a listener |

Jam routes use `X-Jam-Token`; a missing or invalid jam token returns 401 and the
browser treats only that as a jam exit, not as an account sign-out. Account-scoped
routes use the session cookie, `X-Musify-Session`, or `X-Musify-Account`.

---

## Verification

```bash
/home/jacob/.blaze/bin/blaze check .
.venv/bin/python -m unittest tests.test_jams tests.test_cli
```

The Rust server was manually checked on a temporary port and data folder for:
static files and PWA headers, registration/login/logout/password flow, account
switching, library likes/playlists/recent/search, player state persistence, jam
host/join/queue/playback/kick/end permissions, live song search, radio, audio
Range streaming, desktop browser flow, and a 390px mobile viewport without
horizontal overflow.
