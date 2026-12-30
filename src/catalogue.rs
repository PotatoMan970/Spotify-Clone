use std::collections::HashSet;
use std::env;
use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use crate::error::AppError;
use crate::json::{arr, b, n, obj, parse, s, Value};
use crate::models::{track_from_ytdlp, valid_id};

const SEARCH_LIMIT: usize = 20;

fn text(value: Option<&Value>) -> String {
    match value {
        Some(Value::Str(text)) => text.trim().to_string(),
        Some(Value::Num(number)) => {
            if number.fract() == 0.0 { format!("{}", *number as i64) } else { number.to_string() }
        }
        _ => String::new(),
    }
}

fn pick_thumbnail(value: Option<&Value>) -> String {
    let mut best = String::new();
    let mut best_area = -1.0;
    match value {
        Some(Value::Arr(items)) => {
            for item in items {
                let url = text(item.get("url"));
                if url.is_empty() {
                    continue;
                }
                let width = item.get("width").and_then(|v| v.as_f64_loose()).unwrap_or(0.0);
                let height = item.get("height").and_then(|v| v.as_f64_loose()).unwrap_or(0.0);
                let area = width * height;
                if area >= best_area {
                    best_area = area;
                    best = url;
                }
            }
        }
        Some(Value::Obj(_)) => {
            best = text(value.and_then(|v| v.get("url")));
        }
        Some(Value::Str(text)) => best = text.trim().to_string(),
        _ => {}
    }
    best
}

fn artists_from_uploader(uploader: &str, channel_id: &str) -> Value {
    let mut artists = Vec::new();
    if !uploader.is_empty() {
        let mut entry = obj(vec![("name", s(uploader))]);
        if !channel_id.is_empty() {
            entry.set("id", s(channel_id));
        }
        artists.push(entry);
    }
    if artists.is_empty() {
        artists.push(obj(vec![("name", s("Unknown artist"))]));
    }
    arr(artists)
}

fn artist_line_from(uploader: &str) -> String {
    if uploader.is_empty() { "Unknown artist".to_string() } else { uploader.to_string() }
}

pub struct Catalogue {
    ytdlp: PathBuf,
    python: PathBuf,
    project_root: PathBuf,
    audio_dir: PathBuf,
    download_lock: Mutex<()>,
}

impl Catalogue {
    pub fn new(data_dir: &Path) -> Self {
        let mut ytdlp = PathBuf::from("yt-dlp");
        if let Some(custom) = env::var_os("MUSIFY_YTDLP") {
            if !custom.is_empty() {
                ytdlp = PathBuf::from(custom);
            }
        } else {
            let mut candidates: Vec<PathBuf> = Vec::new();
            if let Ok(cwd) = env::current_dir() {
                candidates.push(cwd.join(".venv/bin/yt-dlp"));
            }
            if let Ok(exe) = env::current_exe() {
                if let Some(dir) = exe.parent() {
                    candidates.push(dir.join(".venv/bin/yt-dlp"));
                    candidates.push(dir.join("../.venv/bin/yt-dlp"));
                }
            }
            for candidate in candidates {
                if candidate.is_file() {
                    ytdlp = candidate;
                    break;
                }
            }
        }
        let mut python = PathBuf::from("python3");
        if let Some(custom) = env::var_os("MUSIFY_PYTHON") {
            if !custom.is_empty() {
                python = PathBuf::from(custom);
            }
        } else {
            let mut candidates: Vec<PathBuf> = Vec::new();
            if let Ok(cwd) = env::current_dir() {
                candidates.push(cwd.join(".venv/bin/python"));
            }
            if let Ok(exe) = env::current_exe() {
                if let Some(dir) = exe.parent() {
                    candidates.push(dir.join(".venv/bin/python"));
                    candidates.push(dir.join("../.venv/bin/python"));
                }
            }
            for candidate in candidates {
                if candidate.is_file() {
                    python = candidate;
                    break;
                }
            }
        }
        let mut project_root = env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
        if !project_root.join("musify/lyrics_bridge.py").is_file() {
            if let Ok(exe) = env::current_exe() {
                if let Some(dir) = exe.parent() {
                    if dir.join("musify/lyrics_bridge.py").is_file() {
                        project_root = dir.to_path_buf();
                    } else if dir.join("../musify/lyrics_bridge.py").is_file() {
                        project_root = dir.join("..");
                    }
                }
            }
        }
        Self { ytdlp, python, project_root, audio_dir: data_dir.join("audio-cache"), download_lock: Mutex::new(()) }
    }

    fn run(&self, args: &[String], timeout: Duration) -> Result<(bool, Vec<u8>, Vec<u8>), String> {
        let mut command = Command::new(&self.ytdlp);
        command.args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
        let mut child = command.spawn().map_err(|err| format!("could not start yt-dlp: {}", err))?;
        let mut stdout_pipe = child.stdout.take().ok_or_else(|| "yt-dlp stdout missing".to_string())?;
        let mut stderr_pipe = child.stderr.take().ok_or_else(|| "yt-dlp stderr missing".to_string())?;
        let stdout_handle = thread::spawn(move || {
            let mut buffer = Vec::new();
            let _ = stdout_pipe.read_to_end(&mut buffer);
            buffer
        });
        let stderr_handle = thread::spawn(move || {
            let mut buffer = Vec::new();
            let _ = stderr_pipe.read_to_end(&mut buffer);
            buffer
        });
        let started = Instant::now();
        let mut status = None;
        loop {
            match child.try_wait() {
                Ok(Some(value)) => {
                    status = Some(value);
                    break;
                }
                Ok(None) => {
                    if started.elapsed() > timeout {
                        let _ = child.kill();
                        let _ = child.wait();
                        break;
                    }
                    thread::sleep(Duration::from_millis(40));
                }
                Err(err) => return Err(format!("yt-dlp wait failed: {}", err)),
            }
        }
        let stdout = stdout_handle.join().unwrap_or_default();
        let stderr = stderr_handle.join().unwrap_or_default();
        match status {
            Some(value) => Ok((value.success(), stdout, stderr)),
            None => Err("yt-dlp timed out".to_string()),
        }
    }

    fn run_json(&self, args: &[String], timeout_secs: u64) -> Result<Value, AppError> {
        let (ok, stdout, stderr) = self.run(args, Duration::from_secs(timeout_secs)).map_err(|err| AppError::new(502, err))?;
        if !ok {
            let detail = String::from_utf8_lossy(&stderr).lines().last().unwrap_or("").trim().to_string();
            let message = if detail.is_empty() { "YouTube Music did not answer".to_string() } else { detail.chars().take(240).collect() };
            return Err(AppError::new(502, message));
        }
        let text = String::from_utf8_lossy(&stdout);
        parse(text.trim()).map_err(|_| AppError::new(502, "YouTube Music returned an unexpected answer"))
    }

    fn flat_args(&self, target: &str, extra_limit: Option<usize>) -> Vec<String> {
        let mut args = vec![
            "--flat-playlist".to_string(),
            "--dump-single-json".to_string(),
            "--no-warnings".to_string(),
            "--socket-timeout".to_string(),
            "10".to_string(),
        ];
        if let Some(limit) = extra_limit {
            args.push("--playlist-end".to_string());
            args.push(limit.to_string());
        }
        args.push(target.to_string());
        args
    }

    fn entries(value: &Value) -> Vec<Value> {
        value.get("entries").and_then(|v| v.as_arr()).cloned().unwrap_or_default()
    }

    pub fn search(&self, query: &str, filter: &str) -> Value {
        let clean = query.split_whitespace().collect::<Vec<_>>().join(" ");
        let filter = match filter {
            "songs" | "albums" | "artists" | "playlists" | "videos" => filter,
            _ => "all",
        };
        let mut songs = Vec::new();
        let mut videos = Vec::new();
        let mut albums = Vec::new();
        let mut artists = Vec::new();
        let mut playlists = Vec::new();
        let mut top: Option<Value> = None;
        if clean.is_empty() {
            return obj(vec![
                ("query", s("")), ("filter", s(filter)), ("top", Value::Null),
                ("songs", arr(vec![])), ("albums", arr(vec![])), ("artists", arr(vec![])),
                ("playlists", arr(vec![])), ("videos", arr(vec![])),
            ]);
        }
        if filter == "all" || filter == "songs" || filter == "videos" {
            let target = format!("ytsearch{}:{}", SEARCH_LIMIT, clean);
            let args = self.flat_args(&target, Some(SEARCH_LIMIT));
            if let Ok(value) = self.run_json(&args, 30) {
                let mut seen: HashSet<String> = HashSet::new();
                for entry in Self::entries(&value) {
                    if let Ok(track) = track_from_ytdlp(&entry) {
                        let id = track.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                        if id.is_empty() || !seen.insert(id) {
                            continue;
                        }
                        if filter == "videos" {
                            videos.push(track);
                        } else {
                            if top.is_none() && filter == "all" {
                                top = Some(track.clone());
                            }
                            songs.push(track);
                        }
                    }
                }
                if filter == "all" {
                    if let Some(first) = songs.first().cloned().filter(|_| top.is_none()) {
                        top = Some(first);
                    }
                }
            }
        }
        obj(vec![
            ("query", s(clean)),
            ("filter", s(filter)),
            ("top", top.unwrap_or(Value::Null)),
            ("songs", arr(songs)),
            ("albums", arr(albums.drain(..).collect::<Vec<_>>())),
            ("artists", arr(artists.drain(..).collect::<Vec<_>>())),
            ("playlists", arr(playlists.drain(..).collect::<Vec<_>>())),
            ("videos", arr(videos)),
        ])
    }

    pub fn suggestions(&self, query: &str) -> Vec<String> {
        let clean = query.trim();
        if clean.is_empty() {
            return Vec::new();
        }
        vec![clean.chars().take(80).collect()]
    }

    pub fn browse(&self, params: &str, title: &str) -> Value {
        obj(vec![
            ("title", s(if title.trim().is_empty() { "Browse" } else { title.trim() })),
            ("params", s(params)),
            ("playlists", arr(vec![])),
        ])
    }

    fn collection(&self, id: &str, title_fallback: &str, target: &str, timeout_secs: u64) -> Result<(String, String, String, Vec<Value>, String), AppError> {
        let args = self.flat_args(target, Some(200));
        let raw = self.run_json(&args, timeout_secs)?;
        let title = {
            let value = text(raw.get("title"));
            if value.is_empty() { title_fallback.to_string() } else { value }
        };
        let uploader = {
            let mut value = text(raw.get("channel"));
            if value.is_empty() { value = text(raw.get("uploader")); }
            if value.is_empty() { value = text(raw.get("artist")); }
            value
        };
        let channel_id = text(raw.get("channel_id"));
        let cover = pick_thumbnail(raw.get("thumbnails")).chars().take(1000).collect::<String>();
        let mut tracks = Vec::new();
        for entry in Self::entries(&raw) {
            if let Ok(track) = track_from_ytdlp(&entry) {
                tracks.push(track);
            }
        }
        let _ = id;
        Ok((title, uploader, channel_id, tracks, cover))
    }

    pub fn album(&self, id: &str) -> Result<Value, AppError> {
        let id = valid_id(id, "album id")?;
        let target = if id.starts_with("OLAK") {
            format!("https://music.youtube.com/playlist?list={}", id)
        } else if id.starts_with("MPRE") {
            format!("https://music.youtube.com/browse/{}", id)
        } else {
            format!("https://www.youtube.com/playlist?list={}", id)
        };
        let (title, uploader, channel_id, mut tracks, cover) = self.collection(&id, "Album", &target, 45)
            .map_err(|_| AppError::new(502, "YouTube Music could not load this album right now"))?;
        let artists = artists_from_uploader(&uploader, &channel_id);
        let album_ref = obj(vec![("id", s(id.clone())), ("name", s(title.clone()))]);
        for track in tracks.iter_mut() {
            track.set("album", album_ref.clone());
            if let Some(thumb) = track.get("thumbnail").and_then(|v| v.as_str()) {
                if thumb.is_empty() && !cover.is_empty() {
                    track.set("thumbnail", s(cover.clone()));
                    track.set("thumbnailUrl", s(cover.clone()));
                }
            }
        }
        let duration: f64 = tracks.iter().filter_map(|track| track.get("duration").and_then(|v| v.as_f64_loose())).sum();
        let count = tracks.len();
        Ok(obj(vec![
            ("type", s("album")),
            ("id", s(id)),
            ("title", s(title)),
            ("artists", artists),
            ("artist", s(artist_line_from(&uploader))),
            ("thumbnail", s(cover.clone())),
            ("thumbnailUrl", s(cover)),
            ("year", s("")),
            ("description", s("")),
            ("trackCount", n(count as f64)),
            ("duration", n(duration)),
            ("tracks", arr(tracks)),
        ]))
    }

    pub fn playlist(&self, id: &str) -> Result<Value, AppError> {
        let id = valid_id(id, "playlist id")?;
        let target = format!("https://www.youtube.com/playlist?list={}", id);
        let (title, uploader, _channel_id, tracks, cover) = self.collection(&id, "Playlist", &target, 45)
            .map_err(|_| AppError::new(502, "YouTube Music could not load this playlist right now"))?;
        let duration: f64 = tracks.iter().filter_map(|track| track.get("duration").and_then(|v| v.as_f64_loose())).sum();
        let count = tracks.len();
        Ok(obj(vec![
            ("type", s("playlist")),
            ("id", s(id)),
            ("title", s(title)),
            ("author", s(uploader)),
            ("description", s("")),
            ("thumbnail", s(cover.clone())),
            ("thumbnailUrl", s(cover)),
            ("year", s("")),
            ("trackCount", n(count as f64)),
            ("duration", n(duration)),
            ("tracks", arr(tracks)),
            ("local", b(false)),
        ]))
    }

    pub fn artist(&self, id: &str) -> Result<Value, AppError> {
        let id = valid_id(id, "artist id")?;
        let target = format!("https://www.youtube.com/channel/{}/videos", id);
        let args = self.flat_args(&target, Some(25));
        let raw = self.run_json(&args, 45)
            .map_err(|_| AppError::new(502, "YouTube Music could not load this artist right now"))?;
        let mut name = {
            let value = text(raw.get("channel"));
            if value.is_empty() { text(raw.get("uploader")) } else { value }
        };
        if name.is_empty() {
            name = "Artist".to_string();
        }
        let cover = pick_thumbnail(raw.get("thumbnails")).chars().take(1000).collect::<String>();
        let mut top_tracks = Vec::new();
        for entry in Self::entries(&raw) {
            if top_tracks.len() >= 20 {
                break;
            }
            let mut adjusted = entry.clone();
            if adjusted.get("channel").is_none() && adjusted.get("uploader").is_none() {
                adjusted.set("channel", s(name.clone()));
            }
            if adjusted.get("channel_id").is_none() {
                adjusted.set("channel_id", s(id.clone()));
            }
            if adjusted.get("thumbnails").is_none() && !cover.is_empty() {
                adjusted.set("thumbnail", s(cover.clone()));
            }
            if let Ok(track) = track_from_ytdlp(&adjusted) {
                top_tracks.push(track);
            }
        }
        Ok(obj(vec![
            ("type", s("artist")),
            ("id", s(id)),
            ("title", s(name.clone())),
            ("name", s(name)),
            ("thumbnail", s(cover.clone())),
            ("thumbnailUrl", s(cover)),
            ("description", s("")),
            ("subscribers", s("")),
            ("monthlyListeners", s("")),
            ("top_tracks", arr(top_tracks)),
            ("albums", arr(vec![])),
            ("videos", arr(vec![])),
        ]))
    }

    pub fn radio(&self, video_id: &str) -> Result<Value, AppError> {
        let video_id = valid_id(video_id, "video id")?;
        let target = format!("https://www.youtube.com/watch?v={}&list=RD{}", video_id, video_id);
        let args = self.flat_args(&target, Some(30));
        let raw = self.run_json(&args, 45)
            .map_err(|_| AppError::new(502, "YouTube Music could not build a radio for this song"))?;
        let mut tracks = Vec::new();
        let mut seen: HashSet<String> = HashSet::new();
        for entry in Self::entries(&raw) {
            if let Ok(track) = track_from_ytdlp(&entry) {
                let id = track.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                if id.is_empty() || !seen.insert(id) {
                    continue;
                }
                tracks.push(track);
                if tracks.len() >= 25 {
                    break;
                }
            }
        }
        if tracks.is_empty() {
            return Err(AppError::new(502, "YouTube Music could not build a radio for this song"));
        }
        Ok(obj(vec![
            ("seed", s(video_id)),
            ("title", s("Song radio")),
            ("tracks", arr(tracks)),
        ]))
    }

    fn no_lyrics(video_id: &str) -> Value {
        obj(vec![
            ("videoId", s(video_id)),
            ("lines", arr(vec![])),
            ("plain", s("")),
            ("source", Value::Null),
            ("provider", Value::Null),
            ("hasTimestamps", b(false)),
        ])
    }

    pub fn lyrics(&self, video_id: &str, title: &str, artist: &str, duration: f64) -> Value {
        let bridge = self.project_root.join("musify/lyrics_bridge.py");
        if !bridge.is_file() {
            return Self::no_lyrics(video_id);
        }
        let payload = obj(vec![
            ("video_id", s(video_id)),
            ("title", s(title)),
            ("artist", s(artist)),
            ("duration", n(duration.max(0.0))),
        ]);
        let mut command = Command::new(&self.python);
        command
            .arg(&bridge)
            .current_dir(&self.project_root)
            .env("PYTHONPATH", &self.project_root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        let mut child = match command.spawn() {
            Ok(child) => child,
            Err(_) => return Self::no_lyrics(video_id),
        };
        if let Some(mut stdin) = child.stdin.take() {
            let _ = stdin.write_all(payload.to_json_string().as_bytes());
        }
        let mut stdout_pipe = match child.stdout.take() {
            Some(pipe) => pipe,
            None => return Self::no_lyrics(video_id),
        };
        let mut stderr_pipe = match child.stderr.take() {
            Some(pipe) => pipe,
            None => return Self::no_lyrics(video_id),
        };
        let stdout_handle = thread::spawn(move || {
            let mut buffer = Vec::new();
            let _ = stdout_pipe.read_to_end(&mut buffer);
            buffer
        });
        let stderr_handle = thread::spawn(move || {
            let mut buffer = Vec::new();
            let _ = stderr_pipe.read_to_end(&mut buffer);
            buffer
        });
        let started = Instant::now();
        let mut status = None;
        loop {
            match child.try_wait() {
                Ok(Some(value)) => {
                    status = Some(value);
                    break;
                }
                Ok(None) => {
                    if started.elapsed() > Duration::from_secs(25) {
                        let _ = child.kill();
                        let _ = child.wait();
                        break;
                    }
                    thread::sleep(Duration::from_millis(30));
                }
                Err(_) => break,
            }
        }
        let stdout = stdout_handle.join().unwrap_or_default();
        let _stderr = stderr_handle.join().unwrap_or_default();
        if !status.map(|value| value.success()).unwrap_or(false) {
            return Self::no_lyrics(video_id);
        }
        match parse(String::from_utf8_lossy(&stdout).trim()) {
            Ok(value) if value.as_obj().is_some() => value,
            _ => Self::no_lyrics(video_id),
        }
    }

    pub fn audio_path(&self, video_id: &str) -> Result<PathBuf, AppError> {
        let _guard = self.download_lock.lock().map_err(|_| AppError::internal("audio lock failed"))?;
        let path = self.audio_dir.join(format!("{}.audio", video_id));
        if let Ok(meta) = fs::metadata(&path) {
            if meta.len() > 0 {
                return Ok(path);
            }
        }
        fs::create_dir_all(&self.audio_dir).map_err(|err| AppError::internal(format!("could not create audio cache: {}", err)))?;
        let _ = fs::remove_file(&path);
        let target = format!("https://www.youtube.com/watch?v={}", video_id);
        let args = vec![
            "--no-playlist".to_string(),
            "--no-warnings".to_string(),
            "--no-progress".to_string(),
            "--socket-timeout".to_string(),
            "15".to_string(),
            "-f".to_string(),
            "bestaudio[ext=m4a]/bestaudio[ext=mp4]/bestaudio/best".to_string(),
            "-o".to_string(),
            path.to_string_lossy().to_string(),
            target,
        ];
        let (ok, _stdout, stderr) = self.run(&args, Duration::from_secs(180)).map_err(|err| AppError::new(502, err))?;
        if !ok || !path.is_file() || fs::metadata(&path).map(|meta| meta.len() == 0).unwrap_or(true) {
            let detail = String::from_utf8_lossy(&stderr);
            let last = detail.lines().last().unwrap_or("").trim();
            let message = if last.is_empty() { "Could not load audio for this song.".to_string() } else { format!("Could not load audio: {}", last.chars().take(200).collect::<String>()) };
            let _ = fs::remove_file(&path);
            return Err(AppError::new(502, message));
        }
        Ok(path)
    }

    fn has_mp4_header(path: &Path) -> bool {
        let mut buffer = [0u8; 12];
        if let Ok(mut file) = fs::File::open(path) {
            if let Ok(count) = file.read(&mut buffer[..]) {
                return count >= 8 && &buffer[4..8] == b"ftyp";
            }
        }
        false
    }

    fn convert_with_ffmpeg(&self, input: &Path, output: &Path) -> bool {
        let ffmpeg = env::var_os("MUSIFY_FFMPEG")
            .filter(|value| !value.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("ffmpeg"));
        let temp = output.with_extension(format!("{}.tmp", std::process::id()));
        let _ = fs::remove_file(&temp);
        let mut command = Command::new(ffmpeg);
        command.args(["-y", "-hide_banner", "-loglevel", "error", "-i"]);
        command.arg(input);
        command.args(["-vn", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "mp4"]);
        command.arg(&temp).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        let mut child = match command.spawn() {
            Ok(child) => child,
            Err(_) => return false,
        };
        let started = Instant::now();
        let status = loop {
            match child.try_wait() {
                Ok(Some(value)) => break Some(value),
                Ok(None) => {
                    if started.elapsed() > Duration::from_secs(120) {
                        let _ = child.kill();
                        let _ = child.wait();
                        break None;
                    }
                    thread::sleep(Duration::from_millis(50));
                }
                Err(_) => break None,
            }
        };
        let ok = status.map(|value| value.success()).unwrap_or(false);
        if ok && temp.is_file() && fs::metadata(&temp).map(|meta| meta.len() > 0).unwrap_or(false) {
            if fs::rename(&temp, output).is_ok() {
                return true;
            }
        }
        let _ = fs::remove_file(&temp);
        false
    }

    /// Audio file for Roku players, which play AAC in an MP4 container reliably.
    /// New downloads prefer M4A. Older cached WebM files are converted with
    /// ffmpeg when it is available. If conversion is not possible, the original
    /// file is returned so browsers and other clients keep working.
    pub fn roku_audio_path(&self, video_id: &str) -> Result<PathBuf, AppError> {
        let source = self.audio_path(video_id)?;
        if Self::has_mp4_header(&source) {
            return Ok(source);
        }
        let converted = self.audio_dir.join(format!("{}.m4a", video_id));
        if fs::metadata(&converted).map(|meta| meta.len() > 0).unwrap_or(false) {
            return Ok(converted);
        }
        let _guard = self.download_lock.lock().map_err(|_| AppError::internal("audio lock failed"))?;
        if fs::metadata(&converted).map(|meta| meta.len() > 0).unwrap_or(false) {
            return Ok(converted);
        }
        if self.convert_with_ffmpeg(&source, &converted) {
            return Ok(converted);
        }
        Ok(source)
    }
}
