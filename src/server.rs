use std::collections::{BTreeMap, VecDeque};
use std::fs;
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use crate::catalogue::Catalogue;
use crate::error::AppError;
use crate::jams::JamManager;
use crate::json::{b, n, obj, parse, s, Value};
use crate::models::{valid_id, valid_video_id};
use crate::store::Backend;

const MAX_BODY: usize = 2 * 1024 * 1024;
const COOKIE_NAME: &str = "musify_session";
const SESSION_TTL_SECONDS: i64 = 90 * 24 * 3600;
pub const VERSION: &str = "1.0.0-rust";

pub struct AppState {
    pub backend: Mutex<Backend>,
    pub jams: Mutex<JamManager>,
    pub catalogue: Catalogue,
    pub static_dir: PathBuf,
    pub remote: RemoteHub,
}

const REMOTE_ACTIVE_TTL: Duration = Duration::from_secs(6);
const REMOTE_POLL_WAIT: Duration = Duration::from_secs(4);

#[derive(Clone)]
struct RemotePlayerState {
    title: String,
    artist: String,
    artwork: String,
    position: f64,
    duration: f64,
    is_playing: bool,
}

struct RemoteSlot {
    account_id: String,
    state: Option<RemotePlayerState>,
    last_seen: Instant,
    pending: VecDeque<String>,
}

struct RemoteInner {
    slots: BTreeMap<String, RemoteSlot>,
}

impl RemoteInner {
    fn prune(&mut self, now: Instant) {
        self.slots.retain(|_, slot| now.duration_since(slot.last_seen) < Duration::from_secs(3600));
    }
}

/// Keeps the live browser player state per session token and queues remote
/// commands for the browser that owns that token.
pub struct RemoteHub {
    inner: Mutex<RemoteInner>,
    wake: Condvar,
}

impl RemoteHub {
    fn new() -> Self {
        Self {
            inner: Mutex::new(RemoteInner { slots: BTreeMap::new() }),
            wake: Condvar::new(),
        }
    }

    fn update_state(&self, token: &str, account_id: &str, next: RemotePlayerState) {
        let now = Instant::now();
        let mut inner = match self.inner.lock() {
            Ok(guard) => guard,
            Err(_) => return,
        };
        inner.prune(now);
        let slot = inner.slots.entry(token.to_string()).or_insert_with(|| RemoteSlot {
            account_id: account_id.to_string(),
            state: None,
            last_seen: now,
            pending: VecDeque::new(),
        });
        if slot.account_id != account_id {
            return;
        }
        slot.state = Some(next);
        slot.last_seen = now;
    }

    fn state_payload(&self, token: &str, account_id: &str) -> Value {
        let now = Instant::now();
        let inner = self.inner.lock().ok();
        let active = inner.as_ref().and_then(|guard| guard.slots.get(token)).filter(|slot| {
            slot.account_id == account_id && now.duration_since(slot.last_seen) <= REMOTE_ACTIVE_TTL && slot.state.is_some()
        });
        match active.and_then(|slot| slot.state.as_ref()) {
            Some(player) => obj(vec![
                ("active", b(true)),
                ("title", s(player.title.clone())),
                ("artist", s(player.artist.clone())),
                ("artwork", s(player.artwork.clone())),
                ("position", n(player.position)),
                ("duration", n(player.duration)),
                ("is_playing", b(player.is_playing)),
            ]),
            None => obj(vec![
                ("active", b(false)),
                ("title", Value::Null),
                ("artist", Value::Null),
                ("artwork", Value::Null),
                ("position", n(0.0)),
                ("duration", n(0.0)),
                ("is_playing", b(false)),
            ]),
        }
    }

    fn queue_action(&self, token: &str, account_id: &str, action: &str) -> Result<bool, AppError> {
        let now = Instant::now();
        let mut inner = self.inner.lock().map_err(|_| AppError::internal("remote lock failed"))?;
        inner.prune(now);
        let slot = match inner.slots.get_mut(token) {
            Some(slot) => slot,
            None => return Ok(false),
        };
        if slot.account_id != account_id || now.duration_since(slot.last_seen) > REMOTE_ACTIVE_TTL {
            return Ok(false);
        }
        slot.pending.push_back(action.to_string());
        self.wake.notify_all();
        Ok(true)
    }

    fn next_action(&self, token: &str, account_id: &str, wait: Duration) -> Option<String> {
        let deadline = Instant::now() + wait;
        let mut guard = self.inner.lock().ok()?;
        {
            let slot = guard.slots.entry(token.to_string()).or_insert_with(|| RemoteSlot {
                account_id: account_id.to_string(),
                state: None,
                last_seen: Instant::now(),
                pending: VecDeque::new(),
            });
            if slot.account_id != account_id {
                return None;
            }
            if let Some(action) = slot.pending.pop_front() {
                slot.last_seen = Instant::now();
                return Some(action);
            }
        }
        loop {
            let now = Instant::now();
            if now >= deadline {
                return None;
            }
            {
                let slot = guard.slots.get_mut(token)?;
                slot.last_seen = now;
                if let Some(action) = slot.pending.pop_front() {
                    return Some(action);
                }
            }
            let (next_guard, timed_out) = self.wake.wait_timeout(guard, deadline.saturating_duration_since(now)).ok()?;
            guard = next_guard;
            if timed_out.timed_out() {
                return None;
            }
        }
    }
}

#[derive(Clone)]
struct Request {
    method: String,
    path: String,
    parts: Vec<String>,
    query: BTreeMap<String, String>,
    headers: BTreeMap<String, String>,
    body: Vec<u8>,
}

impl Request {
    fn header(&self, name: &str) -> &str {
        self.headers.get(name).map(|value| value.as_str()).unwrap_or("")
    }

    fn q(&self, name: &str) -> &str {
        self.query.get(name).map(|value| value.as_str()).unwrap_or("")
    }

    fn is_head(&self) -> bool {
        self.method == "HEAD"
    }
}

struct Response {
    status: u16,
    content_type: String,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
    file: Option<(PathBuf, u64, u64)>,
}

impl Response {
    fn json(status: u16, value: &Value) -> Self {
        Self {
            status,
            content_type: "application/json; charset=utf-8".to_string(),
            headers: vec![
                ("Cache-Control".to_string(), "no-store".to_string()),
                ("X-Content-Type-Options".to_string(), "nosniff".to_string()),
                ("Referrer-Policy".to_string(), "same-origin".to_string()),
            ],
            body: value.to_json_string().into_bytes(),
            file: None,
        }
    }

    fn error(status: u16, message: &str) -> Self {
        Self::json(status, &obj(vec![("error", s(message))]))
    }
}

fn reason(status: u16) -> &'static str {
    match status {
        200 => "OK",
        201 => "Created",
        204 => "No Content",
        206 => "Partial Content",
        400 => "Bad Request",
        401 => "Unauthorized",
        403 => "Forbidden",
        404 => "Not Found",
        405 => "Method Not Allowed",
        409 => "Conflict",
        413 => "Payload Too Large",
        416 => "Range Not Satisfiable",
        500 => "Internal Server Error",
        502 => "Bad Gateway",
        503 => "Service Unavailable",
        _ => "OK",
    }
}

fn percent_decode(input: &str, plus_space: bool) -> String {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        let byte = bytes[index];
        if byte == b'%' && index + 2 < bytes.len() {
            let high = (bytes[index + 1] as char).to_digit(16);
            let low = (bytes[index + 2] as char).to_digit(16);
            if let (Some(high), Some(low)) = (high, low) {
                out.push((high * 16 + low) as u8);
                index += 3;
                continue;
            }
        }
        if plus_space && byte == b'+' {
            out.push(b' ');
        } else {
            out.push(byte);
        }
        index += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn parse_query(raw: &str) -> BTreeMap<String, String> {
    let mut query = BTreeMap::new();
    for pair in raw.split('&') {
        if pair.is_empty() {
            continue;
        }
        let (key, value) = match pair.split_once('=') {
            Some((key, value)) => (key, value),
            None => (pair, ""),
        };
        let key = percent_decode(key, true);
        let value = percent_decode(value, true);
        query.entry(key).or_insert(value);
    }
    query
}

fn read_request(stream: &mut TcpStream) -> Result<Request, AppError> {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(20)));
    let mut reader = BufReader::new(stream.try_clone().map_err(|err| AppError::bad_request(format!("connection failed: {}", err)))?);
    let mut line = String::new();
    let read = reader.read_line(&mut line).map_err(|_| AppError::bad_request("could not read request"))?;
    if read == 0 {
        return Err(AppError::bad_request("empty request"));
    }
    let line = line.trim_end_matches(['\r', '\n']);
    let mut pieces = line.split_whitespace();
    let method = pieces.next().unwrap_or("").to_ascii_uppercase();
    let target = pieces.next().unwrap_or("/");
    if method.is_empty() || !target.starts_with('/') {
        return Err(AppError::bad_request("invalid request"));
    }
    let (raw_path, raw_query) = match target.split_once('?') {
        Some((path, query)) => (path, query),
        None => (target, ""),
    };
    let mut headers = BTreeMap::new();
    for _ in 0..100 {
        let mut header_line = String::new();
        let count = reader.read_line(&mut header_line).map_err(|_| AppError::bad_request("could not read headers"))?;
        if count == 0 {
            break;
        }
        let header_line = header_line.trim_end_matches(['\r', '\n']);
        if header_line.is_empty() {
            break;
        }
        if let Some((name, value)) = header_line.split_once(':') {
            headers.insert(name.trim().to_ascii_lowercase(), value.trim().to_string());
        }
    }
    let length = headers.get("content-length").map(|value| value.trim().parse::<usize>().unwrap_or(usize::MAX)).unwrap_or(0);
    if length > MAX_BODY {
        return Err(AppError::new(413, "request body is too large"));
    }
    let mut body = vec![0u8; length];
    if length > 0 {
        reader.read_exact(&mut body).map_err(|_| AppError::bad_request("could not read request body"))?;
    }
    let path = percent_decode(raw_path, false);
    let parts = path.split('/').filter(|part| !part.is_empty()).map(|part| part.to_string()).collect();
    Ok(Request {
        method,
        path,
        parts,
        query: parse_query(raw_query),
        headers,
        body,
    })
}

fn write_response(stream: &mut TcpStream, response: &Response, is_head: bool) {
    let mut head = String::new();
    head.push_str(&format!("HTTP/1.1 {} {}\r\n", response.status, reason(response.status)));
    head.push_str(&format!("Content-Type: {}\r\n", response.content_type));
    let length = if let Some((path, _, len)) = &response.file {
        fs::metadata(path).map(|meta| meta.len()).map(|size| if response.status == 206 { *len } else { size }).unwrap_or(*len)
    } else {
        response.body.len() as u64
    };
    head.push_str(&format!("Content-Length: {}\r\n", length));
    for (name, value) in &response.headers {
        head.push_str(&format!("{}: {}\r\n", name, value));
    }
    head.push_str("Connection: close\r\n\r\n");
    let _ = stream.write_all(head.as_bytes());
    if is_head {
        let _ = stream.flush();
        return;
    }
    if let Some((path, start, len)) = &response.file {
        if let Ok(mut file) = fs::File::open(path) {
            let _ = file.seek(SeekFrom::Start(*start));
            let mut remaining = *len;
            let mut buffer = vec![0u8; 64 * 1024];
            while remaining > 0 {
                let want = remaining.min(buffer.len() as u64) as usize;
                match file.read(&mut buffer[..want]) {
                    Ok(0) => break,
                    Ok(count) => {
                        if stream.write_all(&buffer[..count]).is_err() {
                            break;
                        }
                        remaining -= count as u64;
                    }
                    Err(_) => break,
                }
            }
        }
    } else if !response.body.is_empty() {
        let _ = stream.write_all(&response.body);
    }
    let _ = stream.flush();
}

fn body_object(req: &Request) -> Result<Value, AppError> {
    if req.body.is_empty() {
        return Ok(obj(vec![]));
    }
    let text = std::str::from_utf8(&req.body).map_err(|_| AppError::bad_request("invalid JSON body"))?;
    let value = parse(text).map_err(|_| AppError::bad_request("invalid JSON body"))?;
    if value.as_obj().is_none() {
        return Err(AppError::bad_request("JSON body must be an object"));
    }
    Ok(value)
}

fn text_field(value: &Value, key: &str) -> String {
    value.get(key).and_then(|item| item.as_str()).map(|item| item.to_string()).unwrap_or_default()
}

fn session_token(req: &Request) -> String {
    let header = req.header("x-musify-session").trim();
    if !header.is_empty() {
        return header.to_string();
    }
    let authorization = req.header("authorization").trim();
    if authorization.to_ascii_lowercase().starts_with("bearer ") {
        let token = authorization[7..].trim();
        if !token.is_empty() {
            return token.to_string();
        }
    }
    let cookie = req.header("cookie");
    if cookie.is_empty() {
        return String::new();
    }
    for part in cookie.split(';') {
        let part = part.trim();
        if let Some((name, value)) = part.split_once('=') {
            if name.trim() == COOKIE_NAME {
                return value.trim().to_string();
            }
        }
    }
    String::new()
}

fn session_cookie(token: &str, clear: bool) -> String {
    format!(
        "{}={}; Path=/; HttpOnly; SameSite=Lax; Max-Age={}",
        COOKIE_NAME,
        if clear { "" } else { token },
        if clear { 0 } else { SESSION_TTL_SECONDS }
    )
}

fn requested_account(backend: &mut Backend, req: &Request) -> Result<Option<String>, AppError> {
    let header = req.header("x-musify-account").trim();
    if !header.is_empty() {
        return backend.resolve_account(Some(header)).map(Some);
    }
    let token = session_token(req);
    if token.is_empty() {
        return Ok(None);
    }
    match backend.resolve_session(&token) {
        Some(account_id) => Ok(Some(account_id)),
        None => Err(AppError::unauthorized("your session has ended. Sign in again.")),
    }
}

fn library_account(backend: &mut Backend, req: &Request) -> Result<String, AppError> {
    let requested = requested_account(backend, req)?;
    backend.resolve_account(requested.as_deref())
}

fn account_name(backend: &mut Backend, req: &Request) -> String {
    let account_id = match requested_account(backend, req) {
        Ok(Some(id)) => id,
        _ => return "Listener".to_string(),
    };
    backend.account_get(&account_id).and_then(|account| account.get("name").and_then(|v| v.as_str()).map(|v| v.to_string())).unwrap_or_else(|| "Listener".to_string())
}

fn json_response(status: u16, payload: Value, headers: Vec<(String, String)>) -> Response {
    let mut response = Response::json(status, &payload);
    response.headers.extend(headers);
    response
}

fn content_type_for(path: &Path) -> &'static str {
    match path.extension().and_then(|value| value.to_str()).map(|value| value.to_ascii_lowercase()).as_deref() {
        Some("html") => "text/html; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        Some("js") | Some("mjs") => "text/javascript; charset=utf-8",
        Some("json") => "application/json; charset=utf-8",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("jpg") | Some("jpeg") => "image/jpeg",
        Some("webp") => "image/webp",
        Some("ico") => "image/x-icon",
        Some("txt") => "text/plain; charset=utf-8",
        Some("woff2") => "font/woff2",
        _ => "application/octet-stream",
    }
}

fn serve_static(state: &AppState, req: &Request) -> Result<Response, AppError> {
    if req.method != "GET" && req.method != "HEAD" {
        return Err(AppError::new(405, "method not allowed"));
    }
    let relative = if req.path == "/" || req.path == "/index.html" {
        "index.html".to_string()
    } else if let Some(rest) = req.path.strip_prefix("/static/") {
        rest.to_string()
    } else if req.path == "/favicon.ico" {
        "favicon.svg".to_string()
    } else {
        return Err(AppError::not_found("not found"));
    };
    if relative.is_empty() || relative.contains('\\') || relative.split('/').any(|part| part == ".." || part == ".") {
        return Err(AppError::not_found("not found"));
    }
    let root = state.static_dir.clone();
    let candidate = root.join(&relative);
    if !candidate.is_file() {
        return Err(AppError::not_found("not found"));
    }
    let body = fs::read(&candidate).map_err(|_| AppError::not_found("not found"))?;
    let mut headers = vec![("Cache-Control".to_string(), "no-cache".to_string())];
    if relative == "sw.js" {
        headers.push(("Service-Worker-Allowed".to_string(), "/".to_string()));
    }
    Ok(Response {
        status: 200,
        content_type: content_type_for(&candidate).to_string(),
        headers,
        body,
        file: None,
    })
}

fn audio_mime(path: &Path) -> &'static str {
    let mut buffer = [0u8; 12];
    if let Ok(mut file) = fs::File::open(path) {
        if let Ok(count) = file.read(&mut buffer[..]) {
            if count >= 8 && &buffer[4..8] == b"ftyp" {
                return "audio/mp4";
            }
            if count >= 4 && &buffer[..4] == b"OggS" {
                return "audio/ogg";
            }
            if count >= 4 && buffer[..4] == [0x1a, 0x45, 0xdf, 0xa3] {
                return "audio/webm";
            }
        }
    }
    "audio/mp4"
}

fn serve_stream(state: &AppState, video_id: &str, range_header: &str) -> Result<Response, AppError> {
    let video_id = valid_video_id(video_id)?;
    let path = state.catalogue.audio_path(&video_id)?;
    let size = fs::metadata(&path).map(|meta| meta.len()).unwrap_or(0);
    let mime = audio_mime(&path);
    let mut status = 200u16;
    let mut start = 0u64;
    let mut end = size.saturating_sub(1);
    if !range_header.trim().is_empty() {
        let value = range_header.trim();
        let spec = value.strip_prefix("bytes=").ok_or_else(|| AppError::new(416, "range not satisfiable"))?;
        let (left, right) = spec.split_once('-').ok_or_else(|| AppError::new(416, "range not satisfiable"))?;
        if left.is_empty() && right.is_empty() {
            return Err(range_error(size));
        }
        if left.is_empty() {
            let suffix = right.parse::<u64>().map_err(|_| range_error(size))?;
            start = size.saturating_sub(suffix);
            end = size.saturating_sub(1);
        } else {
            start = left.parse::<u64>().map_err(|_| range_error(size))?;
            end = if right.is_empty() { size.saturating_sub(1) } else { right.parse::<u64>().map_err(|_| range_error(size))? };
        }
        if size == 0 || start >= size || end < start {
            return Err(range_error(size));
        }
        end = end.min(size.saturating_sub(1));
        status = 206;
    }
    let length = if size == 0 { 0 } else { end - start + 1 };
    let mut headers = vec![
        ("Accept-Ranges".to_string(), "bytes".to_string()),
        ("Cache-Control".to_string(), "no-store".to_string()),
        ("X-Content-Type-Options".to_string(), "nosniff".to_string()),
    ];
    if status == 206 {
        headers.push(("Content-Range".to_string(), format!("bytes {}-{}/{}", start, end, size)));
    }
    Ok(Response {
        status,
        content_type: mime.to_string(),
        headers,
        body: Vec::new(),
        file: Some((path, start, length)),
    })
}

fn range_error(size: u64) -> AppError {
    AppError::new(416, &format!("bytes */{}", size))
}

fn handle_api(state: &AppState, req: &Request) -> Result<Response, AppError> {
    let method = req.method.as_str();
    let parts = &req.parts;
    if parts.len() < 2 {
        return Err(AppError::not_found("not found"));
    }
    let head = parts[1].as_str();

    if head == "health" && method == "GET" && parts.len() == 2 {
        return Ok(Response::json(200, &obj(vec![
            ("ok", b(true)),
            ("app", s("Musify")),
            ("version", s(VERSION)),
            ("catalogue", s("YouTube Music")),
        ])));
    }

    if head == "auth" {
        let action = parts.get(2).map(|value| value.as_str()).unwrap_or("");
        if parts.len() != 3 {
            return Err(AppError::not_found("not found"));
        }
        match (action, method) {
            ("session", "GET") => {
                let token = session_token(req);
                let mut account = None;
                let mut invalid = false;
                if !token.is_empty() {
                    let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
                    if let Some(account_id) = backend.resolve_session(&token) {
                        account = backend.account_get(&account_id);
                    } else {
                        invalid = true;
                    }
                }
                let headers = if invalid && !token.is_empty() {
                    vec![("Set-Cookie".to_string(), session_cookie("", true))]
                } else {
                    vec![]
                };
                return Ok(json_response(200, obj(vec![
                    ("authenticated", b(account.is_some())),
                    ("account", account.unwrap_or(Value::Null)),
                ]), headers));
            }
            ("register", "POST") => {
                let body = body_object(req)?;
                let password = body.get("password").and_then(|value| value.as_str()).filter(|value| !value.is_empty()).ok_or_else(|| AppError::bad_request("password is required"))?;
                let name = text_field(&body, "name");
                let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
                let account = backend.create_account(&name, Some(password))?;
                let account_id = account.get("id").and_then(|value| value.as_str()).unwrap_or("").to_string();
                let token = backend.create_session(&account_id)?;
                let payload = obj(vec![("authenticated", b(true)), ("account", account)]);
                return Ok(json_response(201, payload, vec![("Set-Cookie".to_string(), session_cookie(&token, false))]));
            }
            ("login", "POST") => {
                let body = body_object(req)?;
                let identifier = text_field(&body, "name");
                let password = match body.get("password") {
                    Some(Value::Str(value)) => value.clone(),
                    Some(Value::Null) | None => String::new(),
                    Some(Value::Num(number)) => number.to_string(),
                    Some(other) => other.to_json_string(),
                };
                let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
                let (account_id, account) = backend.find_account(&identifier).ok_or_else(|| AppError::unauthorized("incorrect account name or password"))?;
                let account = if backend.has_password(&account_id) {
                    if !backend.verify_password(&account_id, &password) {
                        return Err(AppError::unauthorized("incorrect account name or password"));
                    }
                    account
                } else if !password.is_empty() {
                    backend.set_password(&account_id, &password)?
                } else {
                    account
                };
                let token = backend.create_session(&account_id)?;
                let payload = obj(vec![("authenticated", b(true)), ("account", account)]);
                return Ok(json_response(200, payload, vec![("Set-Cookie".to_string(), session_cookie(&token, false))]));
            }
            ("logout", "POST") => {
                let token = session_token(req);
                if !token.is_empty() {
                    let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
                    backend.delete_session(&token);
                }
                return Ok(json_response(200, obj(vec![("ok", b(true))]), vec![("Set-Cookie".to_string(), session_cookie("", true))]));
            }
            ("password", "POST") => {
                let token = session_token(req);
                if token.is_empty() {
                    return Err(AppError::unauthorized("sign in required"));
                }
                let body = body_object(req)?;
                let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
                let account_id = backend.resolve_session(&token).ok_or_else(|| AppError::unauthorized("sign in required"))?;
                if backend.has_password(&account_id) {
                    let current = text_field(&body, "currentPassword");
                    if !backend.verify_password(&account_id, &current) {
                        return Err(AppError::forbidden("current password is incorrect"));
                    }
                }
                let new_password = body.get("newPassword").and_then(|value| value.as_str()).filter(|value| !value.is_empty()).ok_or_else(|| AppError::bad_request("new password is required"))?;
                let account = backend.set_password(&account_id, new_password)?;
                return Ok(Response::json(200, &obj(vec![("ok", b(true)), ("account", account)])));
            }
            _ => return Err(AppError::not_found("not found")),
        }
    }

    if head == "accounts" {
        if parts.len() == 2 && method == "GET" {
            let backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
            let mut payload = backend.accounts_payload();
            payload.set("downloads", b(false));
            return Ok(Response::json(200, &payload));
        }
        if parts.len() == 2 && method == "POST" {
            let body = body_object(req)?;
            let name = text_field(&body, "name");
            let password = body.get("password").and_then(|value| value.as_str()).filter(|value| !value.is_empty());
            let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
            let account = backend.create_account(&name, password)?;
            let mut payload = backend.accounts_payload();
            payload.set("downloads", b(false));
            payload.set("account", account);
            return Ok(Response::json(201, &payload));
        }
        if parts.len() == 3 {
            let account_id = valid_id(&parts[2], "account id")?;
            let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
            if method == "PUT" {
                let body = body_object(req)?;
                let name = text_field(&body, "name");
                let account = backend.rename_account(&account_id, &name)?;
                let mut payload = backend.accounts_payload();
                payload.set("downloads", b(false));
                payload.set("account", account);
                return Ok(Response::json(200, &payload));
            }
            if method == "DELETE" {
                backend.delete_account(&account_id)?;
                backend.delete_sessions_for_account(&account_id);
                let mut payload = backend.accounts_payload();
                payload.set("downloads", b(false));
                return Ok(Response::json(200, &payload));
            }
        }
        return Err(AppError::not_found("not found"));
    }

    if head == "home" && method == "GET" && parts.len() == 2 {
        let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
        let account_id = library_account(&mut backend, req)?;
        let state_value = backend.load_state(&account_id);
        let playlists: Vec<Value> = state_value.get("playlists").and_then(|value| value.as_arr()).map(|items| items.iter().map(Backend::playlist_summary).collect()).unwrap_or_default();
        let recent: Vec<Value> = state_value.get("recent").and_then(|value| value.as_arr()).map(|items| items.iter().take(12).cloned().collect()).unwrap_or_default();
        let saved_albums: Vec<Value> = state_value.get("savedAlbums").and_then(|value| value.as_arr()).map(|items| items.iter().take(10).cloned().collect()).unwrap_or_default();
        let saved_artists: Vec<Value> = state_value.get("savedArtists").and_then(|value| value.as_arr()).map(|items| items.iter().take(10).cloned().collect()).unwrap_or_default();
        let recent_searches = state_value.get("recentSearches").cloned().unwrap_or_else(|| crate::json::arr(vec![]));
        let liked_count = state_value.get("liked").and_then(|value| value.as_arr()).map(|items| items.len()).unwrap_or(0);
        return Ok(Response::json(200, &obj(vec![
            ("moods", crate::json::arr(vec![])),
            ("shelves", crate::json::arr(vec![])),
            ("recent", crate::json::arr(recent)),
            ("playlists", crate::json::arr(playlists)),
            ("likedCount", n(liked_count as f64)),
            ("savedAlbums", crate::json::arr(saved_albums)),
            ("savedArtists", crate::json::arr(saved_artists)),
            ("recentSearches", recent_searches),
        ])));
    }

    if head == "search" && method == "GET" && parts.len() == 2 {
        let filter = if req.q("filter").is_empty() { "all" } else { req.q("filter") };
        return Ok(Response::json(200, &state.catalogue.search(req.q("q"), filter)));
    }
    if head == "suggestions" && method == "GET" && parts.len() == 2 {
        let suggestions: Vec<Value> = state.catalogue.suggestions(req.q("q")).into_iter().map(s).collect();
        return Ok(Response::json(200, &obj(vec![("suggestions", crate::json::arr(suggestions))])));
    }
    if head == "browse" && method == "GET" && parts.len() == 2 {
        let params = req.q("params");
        if params.len() < 2 || params.len() > 256 || !params.bytes().all(|ch| ch.is_ascii_alphanumeric() || ch == b'_' || ch == b'=' || ch == b'-') {
            return Err(AppError::bad_request("invalid category"));
        }
        return Ok(Response::json(200, &state.catalogue.browse(params, req.q("title"))));
    }
    if head == "album" && method == "GET" && parts.len() == 3 {
        return Ok(Response::json(200, &state.catalogue.album(&parts[2])?));
    }
    if head == "artist" && method == "GET" && parts.len() == 3 {
        return Ok(Response::json(200, &state.catalogue.artist(&parts[2])?));
    }
    if head == "yt" && method == "GET" && parts.len() == 4 && parts[2] == "playlist" {
        return Ok(Response::json(200, &state.catalogue.playlist(&parts[3])?));
    }
    if head == "radio" && method == "GET" && parts.len() == 3 {
        return Ok(Response::json(200, &state.catalogue.radio(&parts[2])?));
    }
    if head == "lyrics" && method == "GET" && parts.len() == 3 {
        let video_id = valid_id(&parts[2], "video id")?;
        return Ok(Response::json(200, &state.catalogue.lyrics(&video_id)));
    }

    if head == "remote" {
        return handle_remote(state, req);
    }

    if head == "jams" {
        return handle_jams(state, req);
    }

    if head == "stream" && (method == "GET" || method == "HEAD") && parts.len() == 3 {
        return serve_stream(state, &parts[2], req.header("range"));
    }

    if head == "library" {
        return handle_library(state, req);
    }

    if head == "search" && parts.len() == 3 && parts[2] == "recent" && (method == "POST" || method == "DELETE") {
        let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
        let account_id = library_account(&mut backend, req)?;
        if method == "POST" {
            let body = body_object(req)?;
            let query = text_field(&body, "query");
            let searches = backend.add_recent_search(&account_id, &query)?;
            return Ok(Response::json(200, &obj(vec![("recentSearches", crate::json::arr(searches.into_iter().map(s).collect()))])));
        }
        backend.clear_recent_searches(&account_id)?;
        return Ok(Response::json(200, &obj(vec![("recentSearches", crate::json::arr(vec![]))])));
    }

    if head == "state" && parts.len() == 2 {
        let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
        let account_id = library_account(&mut backend, req)?;
        if method == "GET" {
            return Ok(Response::json(200, &backend.get_player(&account_id)));
        }
        if method == "PUT" || method == "POST" {
            let body = body_object(req)?;
            let saved = backend.save_player(&account_id, &body)?;
            return Ok(Response::json(200, &saved));
        }
        return Err(AppError::not_found("not found"));
    }

    Err(AppError::not_found("not found"))
}

fn remote_identity(state: &AppState, req: &Request) -> Result<(String, String), AppError> {
    let token = session_token(req);
    if token.is_empty() {
        return Err(AppError::unauthorized("sign in required"));
    }
    let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
    let account_id = backend.resolve_session(&token).ok_or_else(|| AppError::unauthorized("your session has ended. Sign in again."))?;
    Ok((token, account_id))
}

fn clean_text(value: &Value, key: &str, max_len: usize) -> String {
    let text = value.get(key).and_then(|item| item.as_str()).unwrap_or("");
    text.chars().take(max_len).collect()
}

fn handle_remote(state: &AppState, req: &Request) -> Result<Response, AppError> {
    let method = req.method.as_str();
    let parts = &req.parts;
    if parts.len() != 3 {
        return Err(AppError::not_found("not found"));
    }
    match (parts[2].as_str(), method) {
        ("state", "GET") => {
            let (token, account_id) = remote_identity(state, req)?;
            return Ok(Response::json(200, &state.remote.state_payload(&token, &account_id)));
        }
        ("state", "POST") => {
            let (token, account_id) = remote_identity(state, req)?;
            let body = body_object(req)?;
            let position = body.get("position").and_then(|value| value.as_f64()).unwrap_or(0.0);
            let duration = body.get("duration").and_then(|value| value.as_f64()).unwrap_or(0.0);
            let next = RemotePlayerState {
                title: clean_text(&body, "title", 500),
                artist: clean_text(&body, "artist", 500),
                artwork: clean_text(&body, "artwork", 4096),
                position: if position.is_finite() && position > 0.0 { position } else { 0.0 },
                duration: if duration.is_finite() && duration > 0.0 { duration } else { 0.0 },
                is_playing: body.get("is_playing").and_then(|value| value.as_bool()).unwrap_or(false),
            };
            state.remote.update_state(&token, &account_id, next);
            return Ok(Response::json(200, &obj(vec![("ok", b(true))])));
        }
        ("action", "POST") => {
            let (token, account_id) = remote_identity(state, req)?;
            let body = body_object(req)?;
            let action = body.get("action").and_then(|value| value.as_str()).unwrap_or("");
            if !matches!(action, "previous" | "toggle" | "next") {
                return Err(AppError::bad_request("action must be previous, toggle or next"));
            }
            if !state.remote.queue_action(&token, &account_id, action)? {
                return Err(AppError::new(409, "no active player"));
            }
            return Ok(Response::json(200, &obj(vec![
                ("ok", b(true)),
                ("action", s(action)),
                ("queued", b(true)),
            ])));
        }
        ("events", "GET") => {
            let (token, account_id) = remote_identity(state, req)?;
            let action = state.remote.next_action(&token, &account_id, REMOTE_POLL_WAIT);
            let payload = match action {
                Some(action) => obj(vec![("action", s(action))]),
                None => obj(vec![("action", Value::Null)]),
            };
            return Ok(Response::json(200, &payload));
        }
        _ => Err(AppError::not_found("not found")),
    }
}

fn handle_jams(state: &AppState, req: &Request) -> Result<Response, AppError> {
    let method = req.method.as_str();
    let parts = &req.parts;
    if parts.len() == 2 && method == "POST" {
        let body = body_object(req)?;
        let name_from_body = text_field(&body, "name");
        let name = if name_from_body.trim().is_empty() {
            let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
            account_name(&mut backend, req)
        } else {
            name_from_body
        };
        let mut jams = state.jams.lock().map_err(|_| AppError::internal("jam lock failed"))?;
        return Ok(Response::json(201, &jams.create(&name)?));
    }
    if parts.len() < 3 {
        return Err(AppError::not_found("not found"));
    }
    let code = parts[2].as_str();
    let token = req.header("x-jam-token").trim().to_string();
    if parts.len() == 3 && method == "GET" {
        let mut jams = state.jams.lock().map_err(|_| AppError::internal("jam lock failed"))?;
        let jam = jams.state(code, &token)?;
        return Ok(Response::json(200, &obj(vec![("jam", jam)])));
    }
    if parts.len() == 3 && method == "DELETE" {
        let mut jams = state.jams.lock().map_err(|_| AppError::internal("jam lock failed"))?;
        return Ok(Response::json(200, &jams.end(code, &token)?));
    }
    if parts.len() == 4 && parts[3] == "join" && method == "POST" {
        let body = body_object(req)?;
        let name_from_body = text_field(&body, "name");
        let name = if name_from_body.trim().is_empty() {
            let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
            account_name(&mut backend, req)
        } else {
            name_from_body
        };
        let mut jams = state.jams.lock().map_err(|_| AppError::internal("jam lock failed"))?;
        return Ok(Response::json(200, &jams.join(code, &name)?));
    }
    if parts.len() == 4 {
        let action = parts[3].as_str();
        let body = if method == "POST" { Some(body_object(req)?) } else { None };
        let mut jams = state.jams.lock().map_err(|_| AppError::internal("jam lock failed"))?;
        match (action, method) {
            ("leave", "POST") => return Ok(Response::json(200, &jams.leave(code, &token)?)),
            ("end", "POST") => return Ok(Response::json(200, &jams.end(code, &token)?)),
            ("kick", "POST") => {
                let body = body.as_ref().unwrap();
                let member_id = {
                    let value = text_field(body, "memberId");
                    if value.is_empty() { text_field(body, "member_id") } else { value }
                };
                let jam = jams.kick(code, &token, &member_id)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            ("queue", "POST") => {
                let body = body.as_ref().unwrap();
                let tracks = if body.get("tracks").is_some() { body.get("tracks").unwrap() } else { body.get("track").unwrap_or(&Value::Null) };
                if tracks.is_null() {
                    return Err(AppError::bad_request("track or tracks is required"));
                }
                let index = body.get("index").and_then(|value| value.as_i64_loose());
                let jam = jams.add_tracks(code, &token, tracks, index)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            ("play", "POST") => {
                let body = body.as_ref().unwrap();
                let position = body.get("position").and_then(|value| value.as_f64_loose());
                let jam = jams.play(code, &token, position)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            ("pause", "POST") => {
                let body = body.as_ref().unwrap();
                let position = body.get("position").and_then(|value| value.as_f64_loose());
                let jam = jams.pause(code, &token, position)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            ("seek", "POST") => {
                let body = body.as_ref().unwrap();
                let position = body.get("position").and_then(|value| value.as_f64_loose()).ok_or_else(|| AppError::bad_request("position is required"))?;
                let jam = jams.seek(code, &token, position)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            ("next", "POST") => {
                let jam = jams.next(code, &token)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            ("prev", "POST") => {
                let jam = jams.prev(code, &token)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            ("jump", "POST") => {
                let body = body.as_ref().unwrap();
                let index = body.get("index").and_then(|value| value.as_i64_loose()).ok_or_else(|| AppError::bad_request("index is required"))?;
                let playing = body.get("playing").and_then(|value| value.as_bool()).unwrap_or(true);
                let jam = jams.jump(code, &token, index, playing)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            _ => {}
        }
    }
    if parts.len() == 5 && parts[3] == "queue" && method == "POST" {
        let action = parts[4].as_str();
        let body = body_object(req)?;
        let mut jams = state.jams.lock().map_err(|_| AppError::internal("jam lock failed"))?;
        match action {
            "replace" => {
                let tracks = body.get("tracks").unwrap_or(&Value::Null);
                if tracks.is_null() {
                    return Err(AppError::bad_request("tracks is required"));
                }
                let index = body.get("index").and_then(|value| value.as_i64_loose()).unwrap_or(0);
                let playing = body.get("playing").and_then(|value| value.as_bool()).unwrap_or(true);
                let position = body.get("position").and_then(|value| value.as_f64_loose()).unwrap_or(0.0);
                let jam = jams.replace_queue(code, &token, tracks, Some(index), playing, position)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            "remove" => {
                let index = body.get("index").and_then(|value| value.as_i64_loose()).ok_or_else(|| AppError::bad_request("index is required"))?;
                let jam = jams.remove(code, &token, index)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            "move" => {
                let from = body.get("from").and_then(|value| value.as_i64_loose()).ok_or_else(|| AppError::bad_request("from is required"))?;
                let to = body.get("to").and_then(|value| value.as_i64_loose()).ok_or_else(|| AppError::bad_request("to is required"))?;
                let jam = jams.move_track(code, &token, from, to)?;
                return Ok(Response::json(200, &obj(vec![("jam", jam)])));
            }
            _ => return Err(AppError::not_found("not found")),
        }
    }
    Err(AppError::not_found("not found"))
}

fn handle_library(state: &AppState, req: &Request) -> Result<Response, AppError> {
    let method = req.method.as_str();
    let parts = &req.parts;
    let mut backend = state.backend.lock().map_err(|_| AppError::internal("data lock failed"))?;
    let account_id = library_account(&mut backend, req)?;

    if parts.len() == 2 && method == "GET" {
        return Ok(Response::json(200, &backend.library_snapshot(&account_id)));
    }
    if parts.len() == 3 && parts[2] == "search" && method == "GET" {
        return Ok(Response::json(200, &backend.search_library(&account_id, req.q("q"))));
    }
    if parts.len() == 3 && method == "POST" {
        let action = parts[2].as_str();
        let body = body_object(req)?;
        match action {
            "like" => {
                let track = body.get("track").ok_or_else(|| AppError::bad_request("track must be an object"))?;
                let (library, liked) = backend.toggle_like(&account_id, track)?;
                return Ok(Response::json(200, &obj(vec![("library", library), ("liked", b(liked))])));
            }
            "albums" => {
                let album = body.get("album").ok_or_else(|| AppError::bad_request("album must be an object"))?;
                let (library, saved) = backend.toggle_album(&account_id, album)?;
                return Ok(Response::json(200, &obj(vec![("library", library), ("saved", b(saved))])));
            }
            "artists" => {
                let artist = body.get("artist").ok_or_else(|| AppError::bad_request("artist must be an object"))?;
                let (library, saved) = backend.toggle_artist(&account_id, artist)?;
                return Ok(Response::json(200, &obj(vec![("library", library), ("saved", b(saved))])));
            }
            "recent" => {
                let track = body.get("track").ok_or_else(|| AppError::bad_request("track must be an object"))?;
                let context = body.get("context");
                backend.add_recent(&account_id, track, context)?;
                let snapshot = backend.load_state(&account_id);
                return Ok(Response::json(200, &obj(vec![
                    ("recent", snapshot.get("recent").cloned().unwrap_or_else(|| crate::json::arr(vec![]))),
                    ("recentSearches", snapshot.get("recentSearches").cloned().unwrap_or_else(|| crate::json::arr(vec![]))),
                ])));
            }
            "playlists" => {
                let name = text_field(&body, "name");
                let description = text_field(&body, "description");
                let track = body.get("track").filter(|value| !value.is_null());
                let playlist = backend.create_playlist(&account_id, &name, &description, track)?;
                let library = backend.library_snapshot(&account_id);
                return Ok(Response::json(201, &obj(vec![("playlist", playlist), ("library", library)])));
            }
            _ => return Err(AppError::not_found("not found")),
        }
    }
    if parts.len() >= 4 && parts[2] == "playlists" {
        let playlist_id = valid_id(&parts[3], "playlist id")?;
        if parts.len() == 4 && method == "PUT" {
            let body = body_object(req)?;
            let name = body.get("name").and_then(|value| value.as_str());
            let description = body.get("description").and_then(|value| value.as_str());
            let playlist = backend.update_playlist(&account_id, &playlist_id, name, description)?;
            let library = backend.library_snapshot(&account_id);
            return Ok(Response::json(200, &obj(vec![("playlist", playlist), ("library", library)])));
        }
        if parts.len() == 4 && method == "DELETE" {
            backend.delete_playlist(&account_id, &playlist_id)?;
            let library = backend.library_snapshot(&account_id);
            return Ok(Response::json(200, &obj(vec![("library", library)])));
        }
        if parts.len() == 5 && method == "POST" {
            let action = parts[4].as_str();
            let body = body_object(req)?;
            match action {
                "tracks" => {
                    let track = body.get("track").ok_or_else(|| AppError::bad_request("track must be an object"))?;
                    let position = body.get("position").and_then(|value| value.as_i64_loose());
                    let playlist = backend.add_to_playlist(&account_id, &playlist_id, track, position)?;
                    let library = backend.library_snapshot(&account_id);
                    return Ok(Response::json(200, &obj(vec![("playlist", playlist), ("library", library)])));
                }
                "remove" => {
                    let video_id = {
                        let first = text_field(&body, "video_id");
                        if !first.is_empty() { first } else {
                            let second = text_field(&body, "id");
                            if !second.is_empty() { second } else { text_field(&body, "trackId") }
                        }
                    };
                    let index = body.get("index").and_then(|value| value.as_i64_loose());
                    let playlist = backend.remove_from_playlist(&account_id, &playlist_id, &video_id, index)?;
                    let library = backend.library_snapshot(&account_id);
                    return Ok(Response::json(200, &obj(vec![("playlist", playlist), ("library", library)])));
                }
                "reorder" => {
                    let from = body.get("from").and_then(|value| value.as_i64_loose()).ok_or_else(|| AppError::bad_request("from is required"))?;
                    let to = body.get("to").and_then(|value| value.as_i64_loose()).ok_or_else(|| AppError::bad_request("to is required"))?;
                    let playlist = backend.reorder_playlist(&account_id, &playlist_id, from, to)?;
                    let library = backend.library_snapshot(&account_id);
                    return Ok(Response::json(200, &obj(vec![("playlist", playlist), ("library", library)])));
                }
                _ => return Err(AppError::not_found("not found")),
            }
        }
    }
    Err(AppError::not_found("not found"))
}

fn handle_request(state: &AppState, req: &Request) -> Response {
    let result = if req.parts.first().map(|part| part.as_str()) == Some("api") {
        handle_api(state, req)
    } else {
        serve_static(state, req)
    };
    match result {
        Ok(response) => response,
        Err(error) => {
            if error.status == 416 {
                let mut response = Response::error(416, "range not satisfiable");
                response.headers.push(("Content-Range".to_string(), error.message.clone()));
                response.headers.push(("Accept-Ranges".to_string(), "bytes".to_string()));
                response
            } else {
                Response::error(error.status, &error.message)
            }
        }
    }
}

fn handle_connection(state: Arc<AppState>, mut stream: TcpStream) {
    let _ = stream.set_write_timeout(Some(Duration::from_secs(30)));
    let request = match read_request(&mut stream) {
        Ok(request) => request,
        Err(error) => {
            let response = Response::error(error.status, &error.message);
            write_response(&mut stream, &response, false);
            return;
        }
    };
    let is_head = request.is_head();
    let response = handle_request(&state, &request);
    write_response(&mut stream, &response, is_head);
}

pub fn serve(host: &str, port: u16, static_dir: PathBuf, data_dir: PathBuf) -> Result<(), String> {
    let backend = Backend::new(data_dir.clone()).map_err(|err| err.message)?;
    let state = Arc::new(AppState {
        backend: Mutex::new(backend),
        jams: Mutex::new(JamManager::new()),
        catalogue: Catalogue::new(&data_dir),
        static_dir,
        remote: RemoteHub::new(),
    });
    let listener = TcpListener::bind((host, port)).map_err(|err| format!("could not bind {}:{}: {}", host, port, err))?;
    println!("Musify {} listening on http://{}:{}", VERSION, host, port);
    for incoming in listener.incoming() {
        match incoming {
            Ok(stream) => {
                let state = Arc::clone(&state);
                thread::spawn(move || handle_connection(state, stream));
            }
            Err(err) => eprintln!("connection failed: {}", err),
        }
    }
    Ok(())
}
