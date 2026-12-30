# Musify for Roku

A native Roku app for your Musify server. It uses BrightScript and legacy SceneGraph
XML (no RSG 2.0 SDK and no WebView). It is a separate client: the Rust Musify server
still handles accounts, search, library data, audio resolution, caching, and state.

## What the app does

- **Server setup**: enter a server address such as `http://192.168.1.100:8123`.
  The app normalizes the address, saves it on the Roku, and tests it with
  `GET /api/health`. You can change it in Settings at any time.
- **Login**: signs in with `POST /api/auth/login`, reads the `musify_session`
  cookie from `Set-Cookie`, and sends it in the `X-Musify-Session` header.
  It checks the saved session with `GET /api/auth/session` on launch, supports
  logout, and returns to the login screen when a session expires.
- **Home**: recent songs, shortcuts, your playlists, and Liked Songs, from
  `GET /api/home`.
- **Search**: Roku keyboard search with `GET /api/search?q=...&filter=songs`.
  Select a song to play it.
- **Your Library**: Liked Songs, playlists, saved albums, and followed artists
  from `GET /api/library`. Details use `/api/album/{id}`, `/api/artist/{id}`, and
  `/api/yt/playlist/{id}`. Disliked songs are blocked from playback.
- **Native audio**: the SceneGraph `Audio` node plays
  `<server>/api/stream/<videoId>?format=m4a` directly from your Musify server.
  YouTube CDN URLs are never sent to the Roku.
- **Now Playing**: large artwork, title, artist, album, progress bar, current and
  total time, shuffle, previous, play/pause, next, repeat, queue, and back.
  It shows loading, buffering, paused, finished, and error states.
- **Queue**: view the queue, select any queued song, and use shuffle, repeat all,
  repeat one, or repeat off.
- **Saved state**: queue, index, order, shuffle, repeat, source, position, and
  volume are saved with `POST /api/state` and restored from `GET /api/state`.
- **Settings**: server address, connection test, current account, logout,
  reconnect, app and server version, and connection diagnostics.

### Remote control

- **Up/Down**: move between rows (navigation, shelves, tracks).
- **Left/Right**: move between cards and controls. On Now Playing, move across
  the control row.
- **OK**: open or play the focused item.
- **Back**: go to the previous screen, or exit from Home.
- **Play/Pause**: toggle playback on any screen.
- **Rewind / Fast Forward**: seek back or forward 10 seconds.
- **Options (*)**: open Now Playing from most screens.
- **Info**: opens Now Playing when the remote sends it.

The focused item always has a green outline or highlighted tile.

## Directory structure

```text
roku_app/
├── manifest                  Roku channel manifest (title, version, HD UI)
├── source/
│   └── main.brs              Entry point: creates MainScene
├── components/
│   ├── MainScene.xml         Screens, rows, Now Playing layout, Audio, Timer
│   ├── MainScene.brs         App flow, focus, API results, player, remote keys
│   ├── MainSceneLogic.brs    Pure helpers (URLs, JSON, queue, state, cookies)
│   ├── MediaItem.xml/.brs    RowList card and tile item with focus style
│   └── ApiTask.xml/.brs      Async HTTP Task using roUrlTransfer
├── images/
│   └── icon.png              Musify app icon
├── tests/
│   ├── logic_test.brs        BrightScript helper tests (run with brs)
│   ├── run_logic_tests.sh    Runs the helper tests
│   ├── contract_test.py      API contract checks against a temp server
│   └── backend_roku_test.py  Rust backend and M4A stream checks
├── package.sh                Validates and builds the sideload ZIP
├── README.md
└── Spotify-Clone-Roku.zip    Sideload archive (built by package.sh)
```

`tests/`, `package.sh`, `README.md`, and tooling files are not placed in the ZIP.

## Rebuild the ZIP

From the repository root:

```bash
bash roku_app/package.sh
```

The script:

1. Runs `node roku_app/tests/validate.py` (project structure, manifest keys,
   XML correctness, component/script/image references, API path checks).
2. Runs the BrightScript logic tests with `npx --yes brs` when Node is present.
3. Removes the old `roku_app/Spotify-Clone-Roku.zip`.
4. Packages only `manifest`, `source/`, `components/`, and `images/` at the ZIP root.
5. Verifies with Python `zipfile` that `manifest` is at the archive root and that no
   development files are included.

To rebuild and also run the backend Roku checks against a temporary server, use:

```bash
bash roku_app/package.sh --check
```

Set `MUSIFY_CONTRACT_URL=http://127.0.0.1:8123` to add read-only API contract
checks for the running server.

## Prepare the Musify server

The server listens on `127.0.0.1` by default. The Roku cannot reach that address,
so start the server on all local network interfaces:

```bash
./musify-bin --host 0.0.0.0 --port 8123
```

Or, after `cargo build --release`:

```bash
./target/release/musify --host 0.0.0.0 --port 8123
```

Add `--data-dir /path/to/data` if your database is not in `./data`.
The default port is `8123`.

Find the computer's LAN IP address (for example `192.168.1.100`) and allow
TCP port `8123` in the computer firewall for the local network.
Check it from a phone or another computer on the same Wi-Fi:

```text
http://192.168.1.100:8123/api/health
```

Do **not** port-forward or expose the Musify HTTP port to the public internet.
The server uses plain HTTP and local sessions; keep it on your home network or
use a trusted VPN.

## Activate Roku developer mode

1. On the Roku remote, press **Home**, then **Home** again quickly, then
   **Left**, **Right**, **Left**, **Right**.
2. Select **Advanced system settings** → **Developer mode**.
3. Choose **I agree**, enter the code shown on screen, and press **OK**.
4. Note the Roku IP address shown on the developer mode screen.
5. When prompted, enable **Developer installer** and set a password.

You can also enable the **Roku Developer Settings** app from the Roku home screen.
Developer mode may require a free Roku developer account on newer models.

## Sideload the ZIP

1. On a computer on the same network, open:
   `http://<roku-ip>/`
2. Sign in with your Roku developer password.
3. Select **Upload** or **Add channel** and choose `roku_app/Spotify-Clone-Roku.zip`.
4. The installer checks the package. Wait for **Install Success** (it may take
   a minute).
5. The channel appears at the bottom of the Roku home screen as **Musify**.
   Use the channel's Options menu to rename it or assign a shortcut if you like.

This is a development sideload ZIP, not a Roku Store-signed `.pkg`.

### Remote debugging (optional)

Open the debug console before launching the channel:

```text
http://<roku-ip>/console
```

or use `telnet <roku-ip> 8085` / `nc <roku-ip> 8085`. App logs and errors appear
there. The app does not print passwords or session tokens.

## First use

1. Start Musify on your computer with `--host 0.0.0.0`.
2. Launch **Musify** on the Roku.
3. On the Connection screen, select **Enter server address**, type
   `http://192.168.1.100:8123` (replace with your computer's IP), and press **OK**.
4. Select **Save and connect**. The app tests `GET /api/health` and shows the
   server status and version.
5. Select **Continue to login** (or **Create account** on the same screen if you
   do not have one), then enter your Musify account name and password.
6. After login, Home loads. Use Up/Down/Left/Right to browse and OK to play.

To change the server later: open **Settings** from the navigation row, choose
**Server address**, enter the new address, and save. Use **Test connection** to
check it, **Reconnect** to reload with the new address, or **Logout** to sign out.

## Audio format and the backend change

Roku plays AAC audio in an MP4 container reliably. The original server cached
WebM/Opus audio for the web player. To keep the Roku client simple and compatible,
the server has a small backward-compatible change:

- New audio downloads prefer M4A/MP4 audio when `yt-dlp` offers it.
- `GET /api/stream/{videoId}?format=m4a` returns an MP4/AAC file.
- An older cached `.audio` WebM file is converted on demand with `ffmpeg` to
  `<id>.m4a` in the audio cache folder. The converted file is reused after that.
- If `ffmpeg` is not available or conversion fails, the original file is served
  so the browser app keeps working, but the Roku may not play that old song.
  Install `ffmpeg` on the server computer (or set `MUSIFY_FFMPEG=/path/to/ffmpeg`)
  to convert old cached songs.
- Requests without `?format=m4a` and the web player behave as before.
- Range requests work on both paths, so Roku seeking works.

The app sends the stream URL with `streamFormat = "mp4"`. The server only streams
from its own cache or downloads on demand; the Roku never receives YouTube URLs.

## Troubleshooting

**"Could not reach the Musify server" / timeout**

- Confirm Musify is running with `--host 0.0.0.0`, not the default `127.0.0.1`.
- Confirm the Roku and the computer are on the same Wi-Fi/LAN (not a guest
  network or client-isolated Wi-Fi).
- Open `http://<computer-ip>:8123/api/health` in a browser on another device.
- Check the computer firewall allows inbound TCP `8123`.
- Enter the URL with `http://` and the port, for example
  `http://192.168.1.100:8123`. Do not use `localhost` on the Roku: that points to
  the Roku itself.
- In Settings, select **Test connection**. The result appears at the top of the
  screen and in a toast.

**"Wrong account name or password"**

- Use the same account name and password as the web app.
- Account names and sessions are stored on the server in its data folder.
- If you changed the server address or data folder, use the account from that server.

**Session expired**

- The app returns to the login screen with a message. Sign in again. The Roku does
  not store your password.

**A song shows a playback error or does not start**

- Check the server console/log: the server may still be downloading the song with
  `yt-dlp`, or may have no internet access to YouTube Music.
- Wait a few seconds and press Play again (the first request can take time).
- For old cached songs, make sure `ffmpeg` is installed on the server computer.
- Check the Roku debug console for the Audio error message.

**No artwork, or blank cards**

- Missing or broken artwork falls back to a colored tile with the first letter.
- Check that the Roku can load the image host if the thumbnails come from the
  internet; the server may send remote artwork URLs.

**Search returns nothing**

- Confirm the server can reach YouTube Music: try the same search in the web app.
- Empty results show "No songs found" instead of an error.

**The channel does not appear after install**

- Developer mode channels appear at the bottom of the Roku home screen. Scroll
  down, or use the Roku mobile app's Channel list.
- Re-run `bash roku_app/package.sh` after edits, then upload the ZIP again.
- Check the Roku debug console for BrightScript errors.

**Keyboard or dialog does not close**

- Press Back to close the Roku keyboard dialog without changing the value, or
  select **Cancel**.

## Tests

Run the local checks:

```bash
bash roku_app/package.sh --check
python3 roku_app/tests/backend_roku_test.py
MUSIFY_CONTRACT_URL=http://127.0.0.1:8123 python3 roku_app/tests/contract_test.py
```

- `validate.py`: project structure, manifest keys, XML, node ids, API paths.
- `logic_test.brs`: URL normalization, cookie extraction, JSON encoding/parsing,
  track parsing, queue building, dislike blocking, shuffle/repeat order, state
  snapshot/normalization, using `brs` (the BrightScript interpreter).
- `backend_roku_test.py`: starts a temporary Rust server, checks health version,
  register/login, `musify_session` cookie to `X-Musify-Session`, session checks,
  state save/restore shape, M4A conversion, `Content-Range`, and cache reuse.
- `contract_test.py`: checks endpoint response keys used by the Roku app against
  a running server (read-only; does not create accounts or change library data).

Not tested here: a physical Roku, the Roku OS SceneGraph renderer, actual audio
playback on a Roku, and remote key input. BrightScript syntax is parsed, but the
app must be sideloaded to a Roku for final UI and playback verification.

## Security notes

- Passwords are sent only in the login request body to your server and are not
  saved on the Roku. Session tokens are kept in Roku registry memory, not in logs.
- The app uses `X-Musify-Session`; the token is never printed with `print`.
- Do not expose port `8123` to the internet. Use a trusted LAN or VPN.
