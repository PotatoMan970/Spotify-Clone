# Musify

A Spotify-style music player that uses **YouTube Music** as its entire catalogue and audio source. It is written in Python with no web framework and no build step, so every part is easy to read, edit and test.

There are two front ends over the same local server and the same UI code:

- **Website** at `http://127.0.0.1:8123` — responsive on desktop, tablet and phone, and installable as a web app (PWA) on Android and iOS.
- **Desktop UI app** — a standalone app window (no tabs or address bar) started with `python desktop.py`.

Musify supports **family profiles**: each person gets their own liked songs, playlists, saved albums and artists, recent plays, recent searches, queue and offline downloads. Data is stored on the computer running the server in `data/accounts/<profile id>/`. An older single-user `data/state.json` is moved into the first profile named **You** automatically.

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
| `--data-dir PATH` | Where profile data and downloads are saved. Default is `./data`. |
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

The website is mobile-first: below 900px the sidebar becomes a bottom navigation bar with a compact mini player, and the Now Playing screen has large touch controls, Lyrics, Queue and Radio tabs.

### On the same Wi-Fi

1. Start the server so other devices can reach it:
   ```bash
   python run.py --host 0.0.0.0
   ```
2. Find your computer's local IP address (for example `192.168.1.20`) and open `http://192.168.1.20:8123` on the phone.
3. Keep the server running on the computer while you listen.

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

## Family profiles and offline downloads

### Family profiles

- Click your avatar or name in the top-right corner to open **Who is listening?**.
- Add a profile for each family member (up to 20), switch between them, rename them or delete them.
- Each profile has separate liked songs, playlists, saved albums and artists, recent searches, playback queue and downloads. Each phone and the desktop app remember the last profile picked on that device.
- Profiles have **no passwords**. They keep libraries and downloads separate, but anyone who can open Musify can pick any profile. Use Musify on your home network with people you trust.
- Deleting a profile permanently removes its folder, including its downloads. You cannot delete the only profile.

### Offline downloads (desktop)

- Open the three-dot menu on any song and choose **Download for offline**, or use the download button in the player bar while a song is loaded. The menu then shows **Remove download**.
- Open **Downloads** from the sidebar or from the pinned row in Your Library. From there you can play all, shuffle, search inside the list, or remove songs.
- Downloaded audio is saved on the computer that runs Musify in `data/accounts/<profile id>/downloads/` (one file per song plus `downloads.json`). The stream URL then serves that local file, with Range support, instead of the YouTube relay. Each song is limited to 300 MB.
- **Offline mode:** keep the Musify server running (for example the desktop app) with no internet connection. Songs on the profile's **Downloads** page then play from disk. Songs that are not downloaded still need internet.
- Downloads are stored per profile on the server computer. Phones and other browsers see the Downloads page and can play those files while connected to the server, but the audio files are not stored on the phone itself.

---

## Features

- **YouTube Music everywhere:** home shelves, moods and genres, search with top result and Songs / Albums / Artists / Playlists / Videos filters, search suggestions, albums, artists, playlists, song radio, synced and plain lyrics, and music videos.
- **Playback:** audio relayed through the local server with seeking (HTTP Range), queue, shuffle, repeat off/all/one, play next, add to queue, drag-to-reorder upcoming songs, volume and mute.
- **Family profiles:** separate library, queue and downloads for each person, with add, switch, rename and delete. No passwords.
- **Offline downloads:** save songs from any track menu or the player bar, manage them on the Downloads page, and play them from disk without internet in the desktop app.
- **Your Library:** liked songs, local playlists (create, rename, delete, add/remove/reorder tracks, search inside), saved albums, followed artists, recent plays, recent searches, and library search with accent-insensitive, word-order-independent ranking.
- **Browsing:** Spotify-style layout cues (dark panels, green accent, cards, shelves, bottom player, Now Playing overlay) built from scratch with CSS and SVG icons. No Spotify logos or assets are used.
- **Mobile and PWA:** responsive breakpoints at 1180, 900 and 520px, safe-area support, installable manifest, icons, service worker app shell, Media Session, and iOS background-audio hints (`playsinline`, `navigator.audioSession.type = 'playback'`).
- **Keyboard shortcuts (desktop):** `Space` play/pause, `Shift+Left` / `Shift+Right` seek 5 seconds, `Ctrl+K` quick search, `Esc` close panels, right-click a song row for its menu.

---

## How it works

Musify mirrors the separation of concerns of Rustify: a testable core, a thin server, and a UI layer that only talks to the server.

```
run.py                 website entry point (port 8123)
desktop.py             standalone app window + background server
musify/
  config.py            paths, host, port, optional TLS files; env overrides
  server.py            standard-library HTTP server: JSON API, static files, audio relay
  ytmusic.py           YouTube Music adapter (ytmusicapi) with caching and normalisation
  audio.py             audio resolver chain: InnerTube (visionOS) -> yt-dlp fallback
  models.py            pure helpers that shape tracks, albums, artists, playlists
  search.py            accent-folding, word-order-independent local ranking
  player.py            pure queue state machine (mirrors the browser queue rules)
  store.py             local library + player snapshot, atomic JSON writes
  accounts.py          family profiles, legacy state migration, per-profile stores
  downloads.py         per-profile offline downloads: save, list, serve info, remove
  static/
    index.html         app shell and SVG icon sprite
    app.css            dark responsive styling, no framework
    js/core.js         shared helpers, caches, menus, modals, accounts, downloads, API wrapper
    js/player.js       audio engine, queue, persistence, lyrics, radio, video, Media Session
    js/pages.js        home, search, album, artist, playlist, library, downloads, browse views
    js/app.js          boot, routing, profile switching, click/submit/keyboard handling, quick search, drag-and-drop
    manifest.json      PWA manifest
    sw.js              service worker (app shell caching only)
    favicon.svg, icon-180.png, icon-192.png, icon-512.png
tests/                 unittest suite using fakes (no internet needed)
```

### Catalogue

`musify/ytmusic.py` wraps `ytmusicapi` anonymously (no account required). It normalises YouTube's inconsistent search shapes, caches responses for a few minutes, and turns failures into readable errors. For example, YouTube's unfiltered search sometimes omits artists and album for songs; Musify notices this and fills them from the songs-filtered search.

### Audio

The browser never receives a YouTube URL. It requests `/api/stream/<videoId>` and the server relays the bytes, including `Range` requests so seeking works.

1. **Primary:** YouTube's InnerTube player endpoint using the visionOS client profile, which returns directly playable audio quickly. A visitor id is cached, a 1.2 MB probe catches streams the CDN cuts off, and the last working client profile is tried first next time.
2. **Fallback:** `yt-dlp`, slower but self-updating. Keep it current with `python -m pip install -U yt-dlp`.

When an upstream audio URL expires (HTTP 403/404/410), the chain re-resolves it once and retries without restarting playback. The browser retries a failed stream once before showing an error.

### Profiles and downloads storage

- `data/accounts/accounts.json` lists profiles (`id`, `name`, `createdAt`) and the default profile id.
- Each profile's `data/accounts/<profile id>/state.json` holds its library and player snapshot, using the same atomic store as before.
- Each profile's `data/accounts/<profile id>/downloads/` holds downloaded audio files and `downloads.json`.
- On first run, an existing `data/state.json` is moved into the default profile (`default`, named **You**).
- Browser requests send the profile in the `X-Musify-Account` header. Audio elements cannot send headers, so stream URLs include `?account=<profile id>`. The server serves a downloaded local file first; otherwise it uses the YouTube relay.
- A profile delete removes its folder. The last profile cannot be deleted.

### API overview

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | Server status |
| `GET /api/accounts` | List profiles and the default profile |
| `POST /api/accounts` | Create a profile (`{name}`) |
| `PUT /api/accounts/<id>` | Rename a profile (`{name}`) |
| `DELETE /api/accounts/<id>` | Delete a profile and its data |
| `GET /api/home` | YouTube Music shelves and moods plus the active profile's library summaries |
| `GET /api/search?q=&filter=` | YouTube Music search (`all`, `songs`, `albums`, `artists`, `playlists`, `videos`) |
| `GET /api/suggestions?q=` | Search suggestions |
| `GET /api/album/<id>`, `/api/artist/<id>`, `/api/yt/playlist/<id>` | Detail pages |
| `GET /api/radio/<videoId>`, `/api/lyrics/<videoId>` | Song radio and lyrics |
| `GET /api/browse?params=&title=` | Mood/genre playlists |
| `GET /api/stream/<videoId>` | Audio stream with Range support; serves the profile's downloaded file first, then relays YouTube. Accepts `?account=<id>` or the account header |
| `GET /api/downloads` | Downloaded songs for the active profile |
| `POST /api/downloads/<videoId>` | Download a song (`{track}`) for offline listening |
| `DELETE /api/downloads/<videoId>` | Remove a downloaded song |
| `GET /api/library`, `/api/library/search?q=` | Library snapshot and local search for the active profile |
| `POST /api/library/like`, `/albums`, `/artists`, `/recent` | Toggle liked songs, saved albums, followed artists; record recent plays |
| `POST/PUT/DELETE /api/library/playlists...` | Create, rename, delete, add, remove and reorder local playlists |
| `POST/DELETE /api/search/recent` | Recent searches |
| `GET/PUT /api/state` | Player snapshot (queue, order, shuffle, repeat, source, position, volume) |

Library, state, home, downloads and recent-search routes use the `X-Musify-Account` header (missing means the default profile; an unknown id returns 404 `account not found`). Profile routes and the public YouTube Music catalogue routes do not need the header.

The server binds to loopback by default, validates all IDs, keeps request bodies small, and does not fetch arbitrary URLs.

---

## Tests

```bash
python -m unittest discover -s tests
```

The suite has 108 offline tests covering accent-folding search, the queue state machine (shuffle, repeat, remove-current in shuffle order, move), the atomic store and playlists, family profiles and legacy state migration, per-profile offline downloads (ranged chunk fetch, removal, isolation, limits), model normalisation, the audio resolver chain and probe/renewal behaviour, YouTube search shape fixes, and every HTTP route (static files, PWA headers, accounts, catalogue, library, state, downloads, local-file Range streaming and error mapping) with fake YouTube/audio services. It does not need internet access.

Live checks you can run while the server is on port 8123:

```bash
curl http://127.0.0.1:8123/api/health
curl "http://127.0.0.1:8123/api/search?q=daft%20punk"
curl -I http://127.0.0.1:8123/api/stream/_vOcbrUsmjM
```

---

## Troubleshooting

- **Port already in use:** run `python run.py --port 8124` or set `MUSIFY_PORT`. The desktop app uses 8123 by default; pass `--port`.
- **"Tap play to start listening":** mobile browsers block unprompted audio. Tap the play button once; later songs in the queue advance automatically.
- **A song will not play:** update the resolvers with `python -m pip install -U ytmusicapi yt-dlp` and try again. YouTube changes its endpoints from time to time.
- **A download fails:** connect to the internet and try again; the song must be playable online first. Downloads are limited to 300 MB per song. Check the terminal log for the audio error.
- **Offline playback does not work:** keep the Musify server running (for example `python desktop.py`), confirm the song shows on the active profile's **Downloads** page, and play it from there. Songs that are not downloaded need internet.
- **A profile's data is missing:** check the profile selected in the top-right corner. Data lives in `data/accounts/<profile id>/`. Each browser/device remembers its own last profile.
- **PWA install or service worker missing on the phone:** the page is not in a secure context. Use HTTPS as shown above, or test on the computer at `http://127.0.0.1:8123` where it works directly.
- **Phone cannot reach the computer:** make sure the server was started with `--host 0.0.0.0`, both devices are on the same network, and the firewall allows the port.
- **Home shelves are slow or empty:** Musify still loads your local library; press Refresh on Home or check your internet connection.

## Notes

- Musify is an unofficial personal project. It is not affiliated with Spotify or YouTube. YouTube Music is accessed through the community `ytmusicapi` library and direct InnerTube audio requests.
- The UI design follows common dark music-app layout cues; all markup, styles, icons and code here were written for this project.
