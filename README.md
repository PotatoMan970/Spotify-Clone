# Musify

A Spotify-style music player that uses **YouTube Music** as its entire catalogue and audio source. It is written in Python with no web framework and no build step, so every part is easy to read, edit and test.

There are two front ends over the same local server and the same UI code:

- **Website** at `http://127.0.0.1:8123` — responsive on desktop, tablet and phone, and installable as a web app (PWA) on Android and iOS.
- **Desktop UI app** — a standalone app window (no tabs or address bar) started with `python desktop.py`.

Musify has **server accounts**: each account gets its own liked songs, playlists, saved albums and artists, recent plays, recent searches, queue and offline downloads. Accounts, password hashes, sign-in sessions and libraries are stored on the computer running the server in `data/`. Sign in with the same account on your browser and phone at the same time; each device keeps its own sign-in. An older single-user `data/state.json` is moved into the first account named **You** automatically.

---

## 1. Start the website

You need Python 3.11 or newer.

```bash
python -m pip install -r requirements.txt
python run.py
```

Open **http://127.0.0.1:8123**.

On Windows, use `py -m pip ...` and `py run.py` if `python` is not on your PATH.

Useful options:

| Option | What it does |
| --- | --- |
| `--port 8123` | Website port. Default is **8123**. `MUSIFY_PORT` also works. |
| `--host 0.0.0.0` | Listen on your local network so phones on the same Wi-Fi can open the site. Default is `127.0.0.1` (this computer only). |
| `--data-dir PATH` | Where account data, sessions and downloads are saved. Default is `./data`. |
| `--cert FILE --key FILE` | Serve over HTTPS. Needed for installing the PWA on a phone over your local network (see below). |

## 2. Start the desktop UI app

```bash
python desktop.py
```

- Starts the Musify server in a background thread (port **8123**) and opens it in a standalone window using Chrome, Edge, Brave or Chromium in `--app` mode.
- If Musify is already running on port 8123, it opens that server instead of failing.
- The app window has its own browser profile in `data/desktop-profile/`, separate from your normal browser.
- Download songs for offline listening from any song's three-dot menu (**Download for offline**) or the download button in the player bar. The **Downloads** page is in the sidebar and in Your Library.
- If no Chromium-based browser is found, it falls back to opening the website in your default browser.
- Choose a specific browser with the `MUSIFY_BROWSER` environment variable, for example `MUSIFY_BROWSER=/path/to/chrome python desktop.py`.
- Other flags: `--port 8123`, `--host 127.0.0.1`, `--data-dir PATH`.

## 3. Use it on a phone (Android and iOS)

The website is mobile-first: below 900px the sidebar becomes a bottom navigation bar with a compact mini player, and the Now Playing screen has large touch controls, Lyrics, Queue and Radio tabs. The mobile view is locked against pinch zoom and double-tap zoom, and text fields use a 16px font so focusing them does not zoom the page.

### On the same Wi-Fi

1. Start the server so other devices can reach it:
   ```bash
   python run.py --host 0.0.0.0
   ```
2. Find your computer's local IP address (for example `192.168.1.20`) and open `http://192.168.1.20:8123` on the phone.
3. Keep the server running on the computer while you listen.
4. Sign in on the phone with the same account name and password you use in the browser. Both devices stay signed in at the same time.

### Install as an app (PWA) and keep music playing in the background

Browsers only allow service workers, installation and reliable background audio in a **secure context**. `http://127.0.0.1` and `http://localhost` count as secure, but `http://192.168.x.x` does not. For a phone, serve Musify over **HTTPS**.

Easiest option — a local certificate with [mkcert](https://github.com/FiloSottile/mkcert):

```bash
# once: create a local certificate authority and trust it on the phone
mkcert -install
mkcert 192.168.1.20 localhost 127.0.0.1

python run.py --host 0.0.0.0 --cert 192.168.1.20+2.pem --key 192.168.1.20+2-key.pem
```

(The exact file names come from the `mkcert` command. Install the `rootCA.pem` it prints on the phone and trust it, or use a reverse proxy such as Caddy that gets real certificates automatically.)

Then on the phone:

- **Android (Chrome):** open `https://192.168.1.20:8123`, tap the menu, then **Install app** / **Add to Home screen**.
- **iOS (Safari):** open the address, tap **Share**, then **Add to Home Screen**. Open Musify from the home screen icon.

Always start playback with a tap. After that, audio keeps playing when you switch apps, lock the screen, minimise the browser or switch tabs. Lock-screen and notification controls (play, pause, next, previous, seek) work through the Media Session API.

**Limits:** while the app is backgrounded or minimised, audio continues. If you fully close the browser/app or swipe the PWA away from the recent-apps screen, the operating system stops the page and audio stops. That is a platform rule for websites and PWAs; continuing after a full close would need a native app. Musify saves your queue and position so pressing play after reopening resumes where you were.

---

## Accounts and offline downloads

### Server accounts and sign-in

- Open Musify in a browser. If no device is signed in, the sign-in screen asks for an account name and password. Choose **Create account** to make a new one (a name and a password of at least 4 characters).
- Accounts live on the server in `data/accounts/`. Passwords are stored only as salted PBKDF2 hashes, never as plain text.
- Sign in with the same name and password in your browser and on your phone at the same time. Each device gets its own long-lived session cookie (90 days, refreshed while used). Sessions are stored on the server in `data/sessions.json`, so they survive a server restart. Signing out on one device does not sign out the others.
- Each account (up to 20) has separate liked songs, playlists, saved albums and artists, recent searches, playback queue and downloads. Library changes made on one signed-in device are visible on the other devices because they share the same server account.
- Older accounts made before passwords existed have **no password yet**. On the sign-in screen, leave the password blank to sign in, or type a new password to set one on that first sign-in. Open the account menu (top right) to change the password, rename the account, sign out or delete it.
- Deleting an account permanently removes its folder, downloads and all server sessions for that account. You cannot delete the only account.
- Musify accounts are for your own server and home network. Use it with people you trust.

### Offline downloads (desktop)

- Open the three-dot menu on any song and choose **Download for offline**, or use the download button in the player bar while a song is loaded. The menu then shows **Remove download**.
- Open **Downloads** from the sidebar or from the pinned row in Your Library. From there you can play all, shuffle, search inside the list, or remove songs.
- Downloaded audio is saved on the computer that runs Musify in `data/accounts/<account id>/downloads/` (one file per song plus `downloads.json`). The stream URL then serves that local file, with Range support, instead of the YouTube relay. Each song is limited to 300 MB.
- **Offline mode:** keep the Musify server running (for example the desktop app) with no internet connection. Songs on the account's **Downloads** page then play from disk. Songs that are not downloaded still need internet.
- Downloads are stored per account on the server computer. Phones and other browsers signed in to the same account see the Downloads page and can play those files while connected to the server, but the audio files are not stored on the phone itself.

---

## Listening jams

A **jam** is a shared listening room hosted by the Musify server. Open **Jam** in the sidebar or the mobile bottom bar.

- **Start a jam:** the person who starts it becomes the **owner**. Musify shows a simple 6-character code (uppercase letters and digits, with confusing characters such as `I`, `O`, `0` and `1` left out).
- **Join:** other devices open **Jam**, enter the code and join. They can leave at any time from the Jam page. The owner leaving or pressing **End jam** ends the jam for everyone; quiet owners and members are cleaned up automatically after inactivity.
- **Shared queue:** every member can add songs (three-dot menu, clicking a song, **Add to jam queue** / **Play next in jam**) and remove or reorder upcoming songs. Reorder on the Jam page with the arrows, or drag songs in the now-playing Queue tab. The queue is limited to 500 songs and 24 listeners per jam.
- **Owner controls:** only the owner can play, pause, seek, go next/previous, jump to a queue song, replace the queue or clear it. A guest who taps transport controls gets a short message instead of changing playback.
- **Synchronized playback:** the server is the clock. Each state carries a revision, playing flag, base position and server time. Every device polls about twice a second, computes the expected position and corrects its audio when it drifts by more than 0.75 seconds. A new song loads at the server position on every device.
- **Personal state is kept:** while a jam is active, your own queue is not overwritten. Leaving or ending the jam restores the queue and position you had before joining. Reloading the page keeps you in the same jam for that tab.
- **CLI and tools:** the same jam controls are available from the CLI and the JSON API (see below), including `jam watch` to follow state changes.

---

## Synchronized lyrics

Musify parses and times lyrics in the style of Rustify's lyric chain:

- An **LRC parser** handles `[mm:ss.xx]` timestamps, one to three digit minutes/fractions, several timestamps on one line for repeated choruses, enhanced-LRC per-word tags (`<00:12.50>` stripped from the text) and tag lines such as `[ar:…]` (skipped).
- **YouTube Music first:** timed YouTube Music lyrics (for example Musixmatch) are used immediately when they exist. Plain lyrics do not stop the search, because another source may have timings.
- **LRCLIB fallback:** Musify asks LRCLIB using the song's title, artist and duration. Results must pass a strict match before they are shown: the title (ignoring version tags such as *Remastered*, *Live* or *Radio Edit*) must be the same song, an artist must match (allowing accents and longer artist names), and durations must be within 15 seconds. Instrumentals are rejected. Timings that run more than 5 seconds past the song's end are shown as plain text instead of being highlighted out of step.
- **Controls in Now Playing:** the source and **Synced** badge are shown above the lyrics. **Follow** keeps the active line centred; scrolling the lyrics by hand turns Follow off until you turn it back on or tap a line. The **− / +** buttons shift lyric timing in 0.5-second steps, saved per song in the browser. Tapping a timed line seeks to it (the owner seeks in a jam; guests get a message).
- Plain-text fallback comes from YouTube Music or LRCLIB when no timed copy passes the checks. The API returns lines with millisecond `start`/`end` values and a `hasTimestamps` flag.

---

## Command-line interface

The CLI talks to a running Musify server over HTTP and covers accounts and sign-in, catalogue, lyrics, library, playlists, downloads, player state and jams. Use `--json` for machine-readable output, `--account NAME_OR_ID` to override the account for one command, and `--url URL` (or `MUSIFY_URL`) to point at another server. Global options work before or after the command.

```bash
python cli.py --help
python cli.py health
python cli.py search "daft punk" --filter songs
python cli.py lyrics _vOcbrUsmjM --synced --json
python cli.py account register Mia --password "choose-a-password"
python cli.py account whoami
python cli.py account login Mia
python cli.py account password --current "old-password" --new-password "new-password"
python cli.py account logout
python cli.py account list
python cli.py --account You library show
python cli.py playlist create "Road Trip"
python cli.py library like '{"id":"_vOcbrUsmjM","title":"The Game of Love","artist":"Daft Punk","duration":337}'
python cli.py state get --json
```

`account register` creates an account with a password and signs in. `account login` signs in to an existing account. The server session token is saved for that server in the CLI state file (`~/.config/musify/cli.json`, or `--state-file PATH`), so later commands use that account automatically. `account logout` clears it. Pass `--password` or set `MUSIFY_PASSWORD` in scripts; in a terminal the CLI prompts when the option is missing. `account create NAME` still makes a passwordless account, and the server API keeps the older `--account` header override for local tools.

Jam commands save the code and member token in the same CLI state file, so the next command does not need to repeat them. Tokens are stored per server, account and jam; pass `--code CODE` and `--token TOKEN` to manage a jam without saved state, or use `MUSIFY_JAM_CODE` / `MUSIFY_JAM_TOKEN`.

```bash
# Host on the signed-in account, then join from another account
python cli.py jam host --name Alice --json
python cli.py --account Mia jam join ABC234 --json

# Read state, follow changes, add/reorder/remove queue songs
python cli.py jam state --json
python cli.py jam watch --json --interval 0.5
python cli.py --account Mia jam add '{"id":"_vOcbrUsmjM","title":"The Game of Love","artist":"Daft Punk","duration":337}'
python cli.py jam move 1 0
python cli.py jam remove 2

# Owner playback controls
python cli.py jam play --position 12.5
python cli.py jam pause
python cli.py jam seek 42
python cli.py jam next
python cli.py jam prev
python cli.py jam jump 1
python cli.py jam play-queue @tracks.json --index 0

# Owner removes a listener, or leaves/ends the jam
python cli.py jam kick <member-id>
python cli.py --account Mia jam leave
python cli.py jam end
```

Commands that take `TRACK`, `ALBUM`, `ARTIST` or `body` JSON accept inline JSON, `@file.json`, or `-` for stdin. `python cli.py api METHOD PATH --body JSON` sends any API request (with the saved session, selected account and optional `--token`) when a tool needs a route directly. Errors exit with code `1`; with `--json` they print `{"error": ..., "status": ...}` on stderr.

---

## Features

- **YouTube Music everywhere:** home shelves, moods and genres, search with top result and Songs / Albums / Artists / Playlists / Videos filters, search suggestions, albums, artists, playlists, song radio, synced and plain lyrics, and music videos.
- **Listening jams:** server-hosted shared rooms with a 6-character code, owner controls, host removal of listeners, member add/remove/reorder queue rights, join/leave, and server-clocked playback synchronized across devices.
- **Synchronized lyrics:** LRC parser, timed YouTube Music lyrics, strict LRCLIB fallback matching, per-song timing offset, tap-to-seek lines, and Follow auto-scroll that pauses when you browse manually.
- **CLI and JSON API:** manage and read accounts and sign-in, catalogue, lyrics, library, playlists, downloads, state and jams from scripts, with `--json` output, saved session tokens and saved jam tokens.
- **Playback:** audio relayed through the local server with seeking (HTTP Range), queue, shuffle, repeat off/all/one, play next, add to queue, drag-to-reorder upcoming songs, volume and mute.
- **Server accounts and sign-in:** accounts and password hashes live on the server. Sign in on a browser and a phone at the same time with the same account; each device has its own server session. Create, rename, change password, sign out and delete accounts.
- **Offline downloads:** save songs from any track menu or the player bar, manage them on the Downloads page, and play them from disk without internet in the desktop app.
- **Your Library:** liked songs, local playlists (create, rename, delete, add/remove/reorder tracks, search inside), saved albums, followed artists, recent plays, recent searches, and library search with accent-insensitive, word-order-independent ranking.
- **Browsing:** Spotify-style layout cues (dark panels, green accent, cards, shelves, bottom player, Now Playing overlay) built from scratch with CSS and SVG icons. No Spotify logos or assets are used.
- **Mobile and PWA:** responsive breakpoints at 1180, 900 and 520px, safe-area support, installable manifest, icons, service worker app shell, Media Session, iOS background-audio hints (`playsinline`, `navigator.audioSession.type = 'playback'`), and a locked non-zooming mobile viewport.
- **Keyboard shortcuts (desktop):** `Space` play/pause, `Shift+Left` / `Shift+Right` seek 5 seconds, `Ctrl+K` quick search, `Esc` close panels, right-click a song row for its menu.

---

## How it works

Musify mirrors the separation of concerns of Rustify: a testable core, a thin server, and a UI layer that only talks to the server.

```
run.py                 website entry point (port 8123)
desktop.py             standalone app window + background server
cli.py                 command-line entry point (python cli.py ...)
musify/
  config.py            paths, host, port, optional TLS files; env overrides
  server.py            standard-library HTTP server: JSON API, static files, audio relay
  ytmusic.py           YouTube Music adapter (ytmusicapi) with caching and normalisation
  lyrics.py            LRC parser, strict song matching, LRCLIB fallback, lyrics cache
  jams.py              in-memory jam rooms: codes, tokens, queue, clock, permissions
  audio.py             audio resolver chain: InnerTube (visionOS) -> yt-dlp fallback
  models.py            pure helpers that shape tracks, albums, artists, playlists
  search.py            accent-folding, word-order-independent local ranking
  player.py            pure queue state machine (mirrors the browser queue rules)
  store.py             local library + player snapshot, atomic JSON writes
  accounts.py          server accounts, password hashes, legacy migration, per-account stores
  auth.py              server-side sign-in sessions, cookie names, hashed session tokens
  downloads.py         per-account offline downloads: save, list, serve info, remove
  cli.py               HTTP CLI with human and --json output, saved jam sessions
  static/
    index.html         app shell and SVG icon sprite
    app.css            dark responsive styling, no framework
    js/core.js         shared helpers, caches, menus, modals, sign-in gate, account panel, downloads, API wrappers
    js/player.js       audio engine, queue, persistence, jam sync, lyrics, radio, video, Media Session
    js/jam.js          jam session lifecycle, polling and the Jam page
    js/pages.js        home, search, album, artist, playlist, library, downloads, browse views
    js/app.js          boot, sign-in, routing, account panel, click/submit/keyboard handling, quick search, drag-and-drop
    manifest.json      PWA manifest
    sw.js              service worker (app shell caching only)
    favicon.svg, icon-180.png, icon-192.png, icon-512.png
tests/                 unittest suite using fakes (no internet needed)
```

### Catalogue

`musify/ytmusic.py` wraps `ytmusicapi` anonymously (no account required). It normalises YouTube's inconsistent search shapes, caches responses for a few minutes, and turns failures into readable errors. For example, YouTube's unfiltered search sometimes omits artists and album for songs; Musify notices this and fills them from the songs-filtered search.

### Jams

`musify/jams.py` keeps rooms in server memory (codes use an unambiguous 32-character alphabet; member tokens are random secrets and never appear in state views). Every mutation freezes the running clock first. State views expose `position` at `serverNow`, `revision`, `playing`, `queue`, `index`, `track`, `members` and the caller's role. Guest polls touch the member before stale cleanup runs. Owner-only routes check the member role and return 403 for guests. In the browser, `js/jam.js` polls every 500 ms and `applyJamPlayback` in `js/player.js` aligns the audio element, loads new tracks at the shared position, and restores the personal queue when the jam ends.

### Audio

The browser never receives a YouTube URL. It requests `/api/stream/<videoId>` and the server relays the bytes, including `Range` requests so seeking works.

1. **Primary:** YouTube's InnerTube player endpoint using the visionOS client profile, which returns directly playable audio quickly. A visitor id is cached, a 1.2 MB probe catches streams the CDN cuts off, and the last working client profile is tried first next time.
2. **Fallback:** `yt-dlp`, slower but self-updating. Keep it current with `python -m pip install -U yt-dlp`.

When an upstream audio URL expires (HTTP 403/404/410), the chain re-resolves it once and retries without restarting playback. The browser retries a failed stream once before showing an error.

### Accounts, sessions and downloads storage

- `data/accounts/accounts.json` lists accounts (`id`, `name`, `createdAt`, and `passwordHash` when a password is set) plus the server default id. Password hashes are never exposed through the API; account views include a `hasPassword` flag.
- Each account's `data/accounts/<account id>/state.json` holds its library and player snapshot, using the same atomic store as before.
- Each account's `data/accounts/<account id>/downloads/` holds downloaded audio files and `downloads.json`.
- `data/sessions.json` stores sign-in sessions keyed by a SHA-256 hash of each random token, with the account id, timestamps and a 90-day expiry. One account can have up to 20 active sessions (for example desktop and phone together); using a session refreshes it.
- On first run, an existing `data/state.json` is moved into the first account (`default`, named **You**).
- The browser signs in with the `musify_session` cookie (`HttpOnly`, `SameSite=Lax`, 90 days; `Secure` when HTTPS is configured). The CLI sends `X-Musify-Session`; local tools can still send `X-Musify-Account`. Audio elements send the cookie automatically; stream URLs may also include `?account=<account id>`. The server serves a downloaded local file first; otherwise it uses the YouTube relay.
- A deleted account removes its folder, downloads and all its sessions. The last account cannot be deleted.

### API overview

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | Server status |
| `GET /api/auth/session` | Read the signed-in account from the session cookie or `X-Musify-Session` |
| `POST /api/auth/register` | Create an account and sign in (`{name, password}`); sets the session cookie |
| `POST /api/auth/login` | Sign in (`{name, password}`); sets the session cookie |
| `POST /api/auth/password` | Set or change the signed-in account password (`{currentPassword?, newPassword}`) |
| `POST /api/auth/logout` | Delete the current session and clear the cookie |
| `GET /api/accounts` | List accounts and the server default |
| `POST /api/accounts` | Create an account (`{name, password?}`; no password means an open legacy-style account) |
| `PUT /api/accounts/<id>` | Rename an account (`{name}`) |
| `DELETE /api/accounts/<id>` | Delete an account, its data and its sessions |
| `GET /api/home` | YouTube Music shelves and moods plus the active account's library summaries |
| `GET /api/search?q=&filter=` | YouTube Music search (`all`, `songs`, `albums`, `artists`, `playlists`, `videos`) |
| `GET /api/suggestions?q=` | Search suggestions |
| `GET /api/album/<id>`, `/api/artist/<id>`, `/api/yt/playlist/<id>` | Detail pages |
| `GET /api/radio/<videoId>` | Song radio |
| `GET /api/lyrics/<videoId>?title=&artist=&duration=` | Lyrics with millisecond timestamps when synced; falls back to LRCLIB. Returns `{videoId, lines, source, provider, hasTimestamps}` |
| `POST /api/jams` | Start a jam (`{name}` optional); returns `{jam, code, token, memberId, role}` |
| `POST /api/jams/<code>/join` | Join a jam with a code (`{name}` optional) and get a member token |
| `GET /api/jams/<code>` | Read synchronized state; send `X-Jam-Token` |
| `POST /api/jams/<code>/queue` | Any member: add `{track}` or `{tracks: [...]}` (optional `index`) |
| `POST /api/jams/<code>/queue/remove`, `/move`, `/replace` | Any member: remove/move by index; owner: replace queue (`{tracks, index, playing, position}`) |
| `POST /api/jams/<code>/play`, `/pause`, `/seek`, `/next`, `/prev`, `/jump` | Owner only: playback controls (optional/required `position`; `jump` uses `index`) |
| `POST /api/jams/<code>/leave` | Leave as a guest; the owner leaving ends the jam |
| `DELETE /api/jams/<code>` | Owner only: end the jam |
| `GET /api/browse?params=&title=` | Mood/genre playlists |
| `GET /api/stream/<videoId>` | Audio stream with Range support; serves the account's downloaded file first, then relays YouTube. Uses the session cookie, `X-Musify-Account`, or `?account=<id>` |
| `GET /api/downloads` | Downloaded songs for the active account |
| `POST /api/downloads/<videoId>` | Download a song (`{track}`) for offline listening |
| `DELETE /api/downloads/<videoId>` | Remove a downloaded song |
| `GET /api/library`, `/api/library/search?q=` | Library snapshot and local search for the active account |
| `POST /api/library/like`, `/albums`, `/artists`, `/recent` | Toggle liked songs, saved albums, followed artists; record recent plays |
| `POST/PUT/DELETE /api/library/playlists...` | Create, rename, delete, add, remove and reorder local playlists |
| `POST/DELETE /api/search/recent` | Recent searches |
| `GET/PUT /api/state` | Player snapshot (queue, order, shuffle, repeat, source, position, volume) |

Account-scoped routes (library, state, home, downloads and recent searches) use the signed-in session cookie from the browser, the `X-Musify-Session` header from the CLI, or the legacy `X-Musify-Account` header for local tools. If no account is sent, the server default account is used; an unknown id returns 404 `account not found`. An expired or deleted session returns 401 `sign in again`. The `/api/auth/*` routes manage sign-in and `/api/accounts` manages account records; the public YouTube Music catalogue routes do not need an account.

The server binds to loopback by default, validates all IDs, keeps request bodies small, and does not fetch arbitrary URLs.

---

## Tests

```bash
python -m unittest discover -s tests
```

The suite has 157 offline tests covering accent-folding search, the queue state machine (shuffle, repeat, remove-current in shuffle order, move), the atomic store and playlists, server accounts and password hashing, legacy state migration, multiple simultaneous sign-in sessions and session expiry, account deletion with session cleanup, per-account offline downloads (ranged chunk fetch, removal, isolation, limits), model normalisation, the audio resolver chain and probe/renewal behaviour, YouTube search shape fixes, LRC parsing and strict lyric matching, the lyrics provider chain and cache, jam permissions/clock/queue rules and jam HTTP routes, the CLI (accounts and sign-in, catalogue, lyrics, library, playlists, downloads, state, jams, generic API) and every HTTP route (static files, PWA headers, auth, accounts, catalogue, library, state, downloads, local-file Range streaming and error mapping) with fake YouTube/audio services. It does not need internet access.

Live checks you can run while the server is on port 8123:

```bash
curl http://127.0.0.1:8123/api/health
curl "http://127.0.0.1:8123/api/search?q=daft%20punk"
curl -I http://127.0.0.1:8123/api/stream/_vOcbrUsmjM
curl "http://127.0.0.1:8123/api/lyrics/_vOcbrUsmjM?title=The%20Game%20of%20Love&artist=Daft%20Punk&duration=337"
python cli.py health
python cli.py lyrics _vOcbrUsmjM --synced
```

---

## Troubleshooting

- **Port already in use:** run `python run.py --port 8124` or set `MUSIFY_PORT`. The desktop app uses 8123 by default; pass `--port`.
- **"Tap play to start listening":** mobile browsers block unprompted audio. Tap the play button once; later songs in the queue advance automatically.
- **A song will not play:** update the resolvers with `python -m pip install -U ytmusicapi yt-dlp` and try again. YouTube changes its endpoints from time to time.
- **A download fails:** connect to the internet and try again; the song must be playable online first. Downloads are limited to 300 MB per song. Check the terminal log for the audio error.
- **Offline playback does not work:** keep the Musify server running (for example `python desktop.py`), confirm the song shows on the signed-in account's **Downloads** page, and play it from there. Songs that are not downloaded need internet.
- **An account's data is missing:** check the account name in the top-right corner and make sure you signed in with the right account name. Data lives in `data/accounts/<account id>/`. If you changed devices, sign in with the same name and password; both devices then share that account's library.
- **Sign-in says "incorrect account name or password":** account names ignore case and extra spaces, but passwords do not. An older account with no password yet accepts a blank password, or you can type a new password to set one on the first sign-in.
- **Signed out after a long time:** sessions last 90 days and refresh while you use them. Sign in again with the same name and password.
- **PWA install or service worker missing on the phone:** the page is not in a secure context. Use HTTPS as shown above, or test on the computer at `http://127.0.0.1:8123` where it works directly.
- **Phone cannot reach the computer:** make sure the server was started with `--host 0.0.0.0`, both devices are on the same network, and the firewall allows the port.
- **Home shelves are slow or empty:** Musify still loads your local library; press Refresh on Home or check your internet connection.

## Notes

- Musify is an unofficial personal project. It is not affiliated with Spotify or YouTube. YouTube Music is accessed through the community `ytmusicapi` library and direct InnerTube audio requests.
- The lyrics chain and jam model are inspired by the Rustify project: strict provider matching, LRC parsing with offset/follow controls, and a room owner controlling synchronized playback while guests can change the queue.
- Account passwords are hashed with PBKDF2-HMAC-SHA256 and a random salt. Sign-in sessions use random tokens stored only as hashes on the server; browsers keep the token in an HttpOnly cookie.
- The UI design follows common dark music-app layout cues; all markup, styles, icons and code here were written for this project.
