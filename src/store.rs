use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::crypto::{
    base64url_encode, hash_password, hex_encode, now_iso, now_unix, parse_iso, random_bytes, sha256,
    verify_password_hash,
};
use crate::error::AppError;
use crate::json::{arr, b, n, obj, parse, s, Value};
use crate::models::{clean_display_name, track_from_local, valid_id};

const MAX_ACCOUNTS: usize = 20;
const MAX_RECENT: usize = 50;
const MAX_SEARCHES: usize = 10;
const DISLIKED_PLAYLIST_ID: &str = "disliked-songs";
const SESSION_TTL_SECONDS: i64 = 90 * 24 * 3600;
const SESSION_RENEW_AFTER_SECONDS: i64 = 24 * 3600;
const SESSION_TOUCH_AFTER_SECONDS: i64 = 60;

fn valid_account_id(value: &str) -> bool {
    let len = value.len();
    (2..=64).contains(&len)
        && value.bytes().all(|ch| ch.is_ascii_alphanumeric() || ch == b'_' || ch == b'-')
}

fn read_json(path: &Path) -> Option<Value> {
    let text = fs::read_to_string(path).ok()?;
    parse(&text).ok()
}

fn atomic_write_json(path: &Path, value: &Value) -> Result<(), AppError> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|err| AppError::internal(format!("could not create folder: {}", err)))?;
    }
    let name = path.file_name().and_then(|value| value.to_str()).unwrap_or("state.json");
    let temp = path.with_file_name(format!(".{}.{}.{}.tmp", name, std::process::id(), random_bytes(4).iter().map(|v| format!("{:02x}", v)).collect::<String>()));
    fs::write(&temp, value.to_json_string()).map_err(|err| AppError::internal(format!("could not save data: {}", err)))?;
    fs::rename(&temp, path).map_err(|err| {
        let _ = fs::remove_file(&temp);
        AppError::internal(format!("could not replace data: {}", err))
    })
}

fn default_player() -> Value {
    obj(vec![
        ("tracks", arr(vec![])),
        ("index", n(-1)),
        ("order", arr(vec![])),
        ("shuffle", b(false)),
        ("repeat", s("off")),
        ("source", Value::Null),
        ("position", n(0)),
        ("volume", n(0.8)),
    ])
}

fn default_state() -> Value {
    obj(vec![
        ("version", n(1)),
        ("liked", arr(vec![])),
        ("disliked", arr(vec![])),
        ("playlists", arr(vec![])),
        ("savedAlbums", arr(vec![])),
        ("savedArtists", arr(vec![])),
        ("recent", arr(vec![])),
        ("recentSearches", arr(vec![])),
        ("syncClocks", obj(vec![])),
        ("player", default_player()),
    ])
}

fn ensure_state(raw: Option<Value>) -> Value {
    let mut state = match raw {
        Some(value @ Value::Obj(_)) => value,
        _ => default_state(),
    };
    for key in ["liked", "disliked", "playlists", "savedAlbums", "savedArtists", "recent", "recentSearches"] {
        if !matches!(state.get(key), Some(Value::Arr(_))) {
            state.set(key, arr(vec![]));
        }
    }
    if !matches!(state.get("syncClocks"), Some(Value::Obj(_))) {
        state.set("syncClocks", obj(vec![]));
    }
    if !matches!(state.get("player"), Some(Value::Obj(_))) {
        state.set("player", default_player());
    }
    sync_disliked_playlist(&mut state);
    state.set("version", n(1));
    state
}

// Keep the "Disliked Songs" playlist in the user's playlist list in sync with
// the disliked track list. The playlist can not be renamed or deleted by hand.
fn sync_disliked_playlist(state: &mut Value) {
    let disliked = state.get("disliked").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
    let stamp = disliked.first().and_then(|track| track.get("addedAt")).and_then(|v| v.as_str()).unwrap_or("").to_string();
    let thumb = disliked.first().and_then(|track| track.get("thumbnail")).and_then(|v| v.as_str()).unwrap_or("").to_string();
    let count = disliked.len() as f64;
    let Some(playlists) = state.get_mut("playlists").and_then(|v| v.as_arr_mut()) else { return; };
    if let Some(playlist) = playlists.iter_mut().find(|item| item.get("id").and_then(|v| v.as_str()) == Some(DISLIKED_PLAYLIST_ID)) {
        playlist.set("type", s("playlist"));
        playlist.set("title", s("Disliked Songs"));
        playlist.set("name", s("Disliked Songs"));
        playlist.set("description", s("Songs you disliked. Musify skips them in queues and radio."));
        playlist.set("author", s("You"));
        playlist.set("local", b(true));
        playlist.set("special", s("disliked"));
        playlist.set("tracks", arr(disliked));
        playlist.set("trackCount", n(count));
        playlist.set("thumbnail", s(thumb.clone()));
        playlist.set("thumbnailUrl", s(thumb));
        if !stamp.is_empty() {
            playlist.set("updatedAt", s(stamp));
        }
    } else {
        let now = now_iso();
        let created = if stamp.is_empty() { now.clone() } else { stamp.clone() };
        let updated = if stamp.is_empty() { now } else { stamp };
        playlists.insert(0, obj(vec![
            ("type", s("playlist")),
            ("id", s(DISLIKED_PLAYLIST_ID)),
            ("title", s("Disliked Songs")),
            ("name", s("Disliked Songs")),
            ("description", s("Songs you disliked. Musify skips them in queues and radio.")),
            ("author", s("You")),
            ("thumbnail", s(thumb.clone())),
            ("thumbnailUrl", s(thumb)),
            ("trackCount", n(count)),
            ("tracks", arr(disliked)),
            ("createdAt", s(created)),
            ("updatedAt", s(updated)),
            ("local", b(true)),
            ("special", s("disliked")),
        ]));
    }
}

fn clean_password(value: &str) -> Result<String, AppError> {
    let length = value.chars().count();
    if length < 4 {
        return Err(AppError::bad_request("password must be at least 4 characters"));
    }
    if length > 128 {
        return Err(AppError::bad_request("password must be 128 characters or fewer"));
    }
    Ok(value.to_string())
}

fn clean_playlist_name(value: &str) -> Result<String, AppError> {
    let cleaned = value.trim();
    if cleaned.is_empty() {
        return Err(AppError::bad_request("playlist name is required"));
    }
    Ok(cleaned.chars().take(120).collect())
}

fn text_value(value: Option<&Value>) -> String {
    match value {
        Some(Value::Str(text)) => text.clone(),
        Some(Value::Num(number)) => {
            if number.fract() == 0.0 { format!("{}", *number as i64) } else { number.to_string() }
        }
        _ => String::new(),
    }
}

fn now_ms() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|value| value.as_millis() as f64).unwrap_or(0.0)
}

fn clock_get(state: &Value, key: &str) -> f64 {
    state.get("syncClocks").and_then(|value| value.get(key)).and_then(|value| value.as_f64_loose()).unwrap_or(0.0)
}

fn clock_set(state: &mut Value, key: &str, value: f64) {
    if !matches!(state.get("syncClocks"), Some(Value::Obj(_))) {
        state.set("syncClocks", obj(vec![]));
    }
    if let Some(Value::Obj(map)) = state.get_mut("syncClocks") {
        map.insert(key.to_string(), n(value));
    }
}

// A device sends the time of its change. The newest change for each item wins;
// a retry or an older device change does not overwrite a newer one.
fn is_stale(state: &Value, key: &str, client_time: Option<f64>) -> bool {
    match client_time {
        Some(value) => {
            let current = clock_get(state, key);
            current > 0.0 && value <= current
        }
        None => false,
    }
}

fn stamp_clock(state: &mut Value, key: &str, client_time: Option<f64>) {
    let value = client_time.unwrap_or_else(now_ms);
    if value > clock_get(state, key) {
        clock_set(state, key, value);
    }
}

fn has_track(state: &Value, bucket: &str, id: &str) -> bool {
    state.get(bucket).and_then(|value| value.as_arr()).map(|items| {
        items.iter().any(|item| item.get("id").and_then(|v| v.as_str()) == Some(id))
    }).unwrap_or(false)
}

pub struct Backend {
    pub data_dir: PathBuf,
    pub accounts_root: PathBuf,
    accounts: Vec<Value>,
    default_id: String,
    sessions: BTreeMap<String, Value>,
}

impl Backend {
    pub fn new(data_dir: PathBuf) -> Result<Self, AppError> {
        fs::create_dir_all(&data_dir).map_err(|err| AppError::internal(format!("could not create data folder: {}", err)))?;
        let accounts_root = data_dir.join("accounts");
        fs::create_dir_all(&accounts_root).map_err(|err| AppError::internal(format!("could not create accounts folder: {}", err)))?;
        let index_path = accounts_root.join("accounts.json");
        let first_run = !index_path.exists();

        let mut accounts: Vec<Value> = Vec::new();
        let mut default_id: Option<String> = None;
        if let Some(Value::Obj(index)) = read_json(&index_path) {
            if let Some(items) = index.get("accounts").and_then(|value| value.as_arr()) {
                for item in items {
                    let id = text_value(item.get("id"));
                    if !valid_account_id(&id) || accounts.iter().any(|acc| acc.get("id").and_then(|v| v.as_str()) == Some(id.as_str())) {
                        continue;
                    }
                    let name = clean_display_name(&text_value(item.get("name")), "account name").unwrap_or_else(|_| "Profile".to_string());
                    let created = item.get("createdAt").and_then(|v| v.as_str()).filter(|v| !v.is_empty()).map(|v| v.to_string()).unwrap_or_else(now_iso);
                    let mut account = obj(vec![("id", s(id.clone())), ("name", s(name)), ("createdAt", s(created))]);
                    if let Some(stored) = item.get("passwordHash").and_then(|v| v.as_str()) {
                        if stored.starts_with("pbkdf2_sha256$") {
                            account.set("passwordHash", s(stored));
                        }
                    }
                    if let Some(avatar) = item.get("avatar").and_then(|v| v.as_str()) {
                        let expected = format!("/api/accounts/{}/avatar", id);
                        if avatar == expected || avatar.starts_with(&format!("{}?v=", expected)) {
                            account.set("avatar", s(avatar));
                        }
                    }
                    accounts.push(account);
                }
            }
            if let Some(candidate) = index.get("defaultId").and_then(|v| v.as_str()) {
                if accounts.iter().any(|acc| acc.get("id").and_then(|v| v.as_str()) == Some(candidate)) {
                    default_id = Some(candidate.to_string());
                }
            }
        }
        if accounts.is_empty() {
            accounts.push(obj(vec![
                ("id", s("default")),
                ("name", s("You")),
                ("createdAt", s(now_iso())),
            ]));
            default_id = Some("default".to_string());
        }
        let default_id = default_id.unwrap_or_else(|| accounts[0].get("id").and_then(|v| v.as_str()).unwrap_or("default").to_string());

        let mut backend = Self { data_dir: data_dir.clone(), accounts_root: accounts_root.clone(), accounts, default_id, sessions: BTreeMap::new() };
        backend.save_accounts()?;

        if first_run {
            let legacy = data_dir.join("state.json");
            if legacy.exists() {
                let target = backend.state_path(&backend.default_id);
                if !target.exists() {
                    if let Some(parent) = target.parent() {
                        let _ = fs::create_dir_all(parent);
                    }
                    if fs::rename(&legacy, &target).is_err() {
                        if fs::copy(&legacy, &target).is_ok() {
                            let _ = fs::remove_file(&legacy);
                        }
                    }
                }
            }
        }

        let sessions_path = data_dir.join("sessions.json");
        if let Some(Value::Obj(raw)) = read_json(&sessions_path) {
            if let Some(Value::Obj(items)) = raw.get("sessions") {
                for (key, entry) in items {
                    if key.len() != 64 || entry.as_obj().is_none() {
                        continue;
                    }
                    let account_id = text_value(entry.get("accountId"));
                    if !backend.account_exists(&account_id) {
                        continue;
                    }
                    let created = entry.get("createdAt").and_then(|v| v.as_str()).unwrap_or("").to_string();
                    let last_seen = entry.get("lastSeenAt").and_then(|v| v.as_str()).filter(|v| !v.is_empty()).unwrap_or(&created).to_string();
                    let expires = entry.get("expiresAt").and_then(|v| v.as_str()).unwrap_or("").to_string();
                    backend.sessions.insert(key.clone(), obj(vec![
                        ("accountId", s(account_id)),
                        ("createdAt", s(created)),
                        ("lastSeenAt", s(last_seen)),
                        ("expiresAt", s(expires)),
                    ]));
                }
            }
        }
        backend.prune_sessions();
        backend.save_sessions()?;
        Ok(backend)
    }

    fn save_accounts(&self) -> Result<(), AppError> {
        let payload = obj(vec![
            ("version", n(1)),
            ("defaultId", s(self.default_id.clone())),
            ("accounts", arr(self.accounts.clone())),
        ]);
        atomic_write_json(&self.accounts_root.join("accounts.json"), &payload)
    }

    fn save_sessions(&self) -> Result<(), AppError> {
        let mut map = BTreeMap::new();
        for (key, value) in &self.sessions {
            map.insert(key.clone(), value.clone());
        }
        let payload = obj(vec![("version", n(1)), ("sessions", Value::Obj(map))]);
        let path = self.data_dir.join("sessions.json");
        atomic_write_json(&path, &payload)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(&path, fs::Permissions::from_mode(0o600));
        }
        Ok(())
    }

    fn prune_sessions(&mut self) {
        let now = now_unix().unwrap_or(0);
        let account_ids: Vec<String> = self.accounts.iter().filter_map(|acc| acc.get("id").and_then(|v| v.as_str()).map(|v| v.to_string())).collect();
        self.sessions.retain(|_, entry| {
            let account_id = entry.get("accountId").and_then(|v| v.as_str()).unwrap_or("");
            let expires = entry.get("expiresAt").and_then(|v| v.as_str()).and_then(parse_iso);
            account_ids.iter().any(|id| id == account_id) && expires.map(|value| value > now).unwrap_or(false)
        });
    }

    // ── Accounts ─────────────────────────────────────────────────────────────
    pub fn accounts_payload(&self) -> Value {
        let accounts = self.accounts.iter().map(public_account).collect();
        obj(vec![("accounts", arr(accounts)), ("defaultId", s(self.default_id.clone()))])
    }

    pub fn account_exists(&self, account_id: &str) -> bool {
        self.accounts.iter().any(|account| account.get("id").and_then(|v| v.as_str()) == Some(account_id))
    }

    pub fn default_id(&self) -> String {
        self.default_id.clone()
    }

    pub fn resolve_account(&self, requested: Option<&str>) -> Result<String, AppError> {
        match requested {
            Some(value) if !value.is_empty() => {
                if self.account_exists(value) {
                    Ok(value.to_string())
                } else {
                    Err(AppError::not_found("account not found"))
                }
            }
            _ => Ok(self.default_id.clone()),
        }
    }

    pub fn account_get(&self, account_id: &str) -> Option<Value> {
        self.accounts.iter().find(|account| account.get("id").and_then(|v| v.as_str()) == Some(account_id)).map(public_account)
    }

    fn account_raw(&self, account_id: &str) -> Option<&Value> {
        self.accounts.iter().find(|account| account.get("id").and_then(|v| v.as_str()) == Some(account_id))
    }

    pub fn find_account(&self, identifier: &str) -> Option<(String, Value)> {
        let text = identifier.trim();
        if text.is_empty() {
            return None;
        }
        if let Some(account) = self.account_raw(text) {
            let id = text.to_string();
            return Some((id, public_account(account)));
        }
        let folded = text.to_lowercase();
        for account in &self.accounts {
            let name = account.get("name").and_then(|v| v.as_str()).unwrap_or("");
            if name.to_lowercase() == folded {
                let id = account.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
                return Some((id, public_account(account)));
            }
        }
        None
    }

    pub fn has_password(&self, account_id: &str) -> bool {
        self.account_raw(account_id)
            .and_then(|account| account.get("passwordHash"))
            .and_then(|value| value.as_str())
            .map(|value| !value.is_empty())
            .unwrap_or(false)
    }

    pub fn verify_password(&self, account_id: &str, password: &str) -> bool {
        match self.account_raw(account_id).and_then(|account| account.get("passwordHash")).and_then(|value| value.as_str()) {
            Some(stored) if !stored.is_empty() => verify_password_hash(password, stored),
            _ => false,
        }
    }

    pub fn set_password(&mut self, account_id: &str, password: &str) -> Result<Value, AppError> {
        let clean = clean_password(password)?;
        let index = self.accounts.iter().position(|account| account.get("id").and_then(|v| v.as_str()) == Some(account_id))
            .ok_or_else(|| AppError::not_found("account not found"))?;
        let hash = hash_password(&clean);
        self.accounts[index].set("passwordHash", s(hash));
        self.save_accounts()?;
        Ok(public_account(&self.accounts[index]))
    }

    pub fn create_account(&mut self, name: &str, password: Option<&str>) -> Result<Value, AppError> {
        let clean_name = clean_display_name(name, "account name")?;
        let password_hash = match password {
            Some(value) if !value.is_empty() => Some(hash_password(&clean_password(value)?)),
            _ => None,
        };
        if self.accounts.len() >= MAX_ACCOUNTS {
            return Err(AppError::bad_request(format!("Musify supports at most {} accounts", MAX_ACCOUNTS)));
        }
        let folded = clean_name.to_lowercase();
        if self.accounts.iter().any(|account| account.get("name").and_then(|v| v.as_str()).unwrap_or("").to_lowercase() == folded) {
            return Err(AppError::bad_request("an account with that name already exists"));
        }
        let mut id;
        loop {
            let random = hex_encode(&random_bytes(5));
            id = format!("acc-{}", random);
            if !self.account_exists(&id) {
                break;
            }
        }
        let mut account = obj(vec![
            ("id", s(id.clone())),
            ("name", s(clean_name)),
            ("createdAt", s(now_iso())),
        ]);
        if let Some(hash) = password_hash {
            account.set("passwordHash", s(hash));
        }
        self.accounts.push(account.clone());
        let _ = fs::create_dir_all(self.accounts_root.join(&id));
        self.save_accounts()?;
        Ok(public_account(&account))
    }

    pub fn rename_account(&mut self, account_id: &str, name: &str) -> Result<Value, AppError> {
        let clean = clean_display_name(name, "account name")?;
        let folded = clean.to_lowercase();
        if self.accounts.iter().any(|account| {
            let id = account.get("id").and_then(|v| v.as_str()).unwrap_or("");
            id != account_id && account.get("name").and_then(|v| v.as_str()).unwrap_or("").to_lowercase() == folded
        }) {
            return Err(AppError::bad_request("an account with that name already exists"));
        }
        let index = self.accounts.iter().position(|account| account.get("id").and_then(|v| v.as_str()) == Some(account_id))
            .ok_or_else(|| AppError::not_found("account not found"))?;
        self.accounts[index].set("name", s(clean));
        self.save_accounts()?;
        Ok(public_account(&self.accounts[index]))
    }

    pub fn set_avatar(&mut self, account_id: &str, data_url: &str) -> Result<Value, AppError> {
        let index = self.accounts.iter().position(|account| account.get("id").and_then(|v| v.as_str()) == Some(account_id))
            .ok_or_else(|| AppError::not_found("account not found"))?;
        let folder = self.accounts_root.join(account_id);
        for ext in ["png", "jpg", "webp"] {
            let _ = fs::remove_file(folder.join(format!("avatar.{}", ext)));
        }
        let trimmed = data_url.trim();
        if trimmed.is_empty() {
            self.accounts[index].remove("avatar");
            self.save_accounts()?;
            return Ok(public_account(&self.accounts[index]));
        }
        let (mime, payload) = trimmed.split_once(',').ok_or_else(|| AppError::bad_request("invalid image data"))?;
        let ext = match mime.trim().to_lowercase().as_str() {
            "data:image/png;base64" => "png",
            "data:image/jpeg;base64" | "data:image/jpg;base64" => "jpg",
            "data:image/webp;base64" => "webp",
            _ => return Err(AppError::bad_request("use a PNG, JPEG or WebP image")),
        };
        let bytes = decode_base64(payload).ok_or_else(|| AppError::bad_request("invalid image data"))?;
        if bytes.is_empty() || bytes.len() > 1_500_000 {
            return Err(AppError::bad_request("image must be 1.5 MB or smaller"));
        }
        fs::create_dir_all(&folder).map_err(|err| AppError::internal(format!("could not save image: {}", err)))?;
        fs::write(folder.join(format!("avatar.{}", ext)), &bytes).map_err(|err| AppError::internal(format!("could not save image: {}", err)))?;
        let version = hex_encode(&random_bytes(4));
        let url = format!("/api/accounts/{}/avatar?v={}", account_id, version);
        self.accounts[index].set("avatar", s(url));
        self.save_accounts()?;
        Ok(public_account(&self.accounts[index]))
    }

    pub fn avatar_path(&self, account_id: &str) -> Option<PathBuf> {
        let folder = self.accounts_root.join(account_id);
        for ext in ["png", "jpg", "webp"] {
            let candidate = folder.join(format!("avatar.{}", ext));
            if candidate.is_file() {
                return Some(candidate);
            }
        }
        None
    }

    pub fn delete_account(&mut self, account_id: &str) -> Result<(), AppError> {
        if !self.account_exists(account_id) {
            return Err(AppError::not_found("account not found"));
        }
        if self.accounts.len() <= 1 {
            return Err(AppError::bad_request("you cannot delete the only profile"));
        }
        self.accounts.retain(|account| account.get("id").and_then(|v| v.as_str()) != Some(account_id));
        if self.default_id == account_id {
            self.default_id = self.accounts[0].get("id").and_then(|v| v.as_str()).unwrap_or("default").to_string();
        }
        self.save_accounts()?;
        self.delete_sessions_for_account(account_id);
        let _ = fs::remove_dir_all(self.accounts_root.join(account_id));
        Ok(())
    }

    // ── Sessions ─────────────────────────────────────────────────────────────
    pub fn create_session(&mut self, account_id: &str) -> Result<String, AppError> {
        if !self.account_exists(account_id) {
            return Err(AppError::not_found("account not found"));
        }
        let token = base64url_encode(&random_bytes(32));
        let key = hex_encode(&sha256(token.as_bytes()));
        let now = now_unix().unwrap_or(0);
        self.prune_sessions();
        let mut existing: Vec<(String, i64)> = self.sessions.iter().filter_map(|(key, entry)| {
            if entry.get("accountId").and_then(|v| v.as_str()) == Some(account_id) {
                let last = entry.get("lastSeenAt").and_then(|v| v.as_str()).and_then(parse_iso).unwrap_or(0);
                Some((key.clone(), last))
            } else {
                None
            }
        }).collect();
        existing.sort_by_key(|item| item.1);
        while existing.len() >= 20 {
            if let Some((old_key, _)) = existing.first().cloned() {
                self.sessions.remove(&old_key);
                existing.remove(0);
            } else {
                break;
            }
        }
        self.sessions.insert(key, obj(vec![
            ("accountId", s(account_id)),
            ("createdAt", s(now_iso())),
            ("lastSeenAt", s(now_iso())),
            ("expiresAt", s(crate::crypto::iso_from_unix(now + SESSION_TTL_SECONDS))),
        ]));
        self.save_sessions()?;
        Ok(token)
    }

    pub fn resolve_session(&mut self, token: &str) -> Option<String> {
        if token.is_empty() {
            return None;
        }
        let key = hex_encode(&sha256(token.as_bytes()));
        let entry = self.sessions.get(&key)?.clone();
        let now = now_unix().unwrap_or(0);
        let expires = entry.get("expiresAt").and_then(|v| v.as_str()).and_then(parse_iso).unwrap_or(0);
        let account_id = entry.get("accountId").and_then(|v| v.as_str()).unwrap_or("").to_string();
        if expires <= now || !self.account_exists(&account_id) {
            self.sessions.remove(&key);
            let _ = self.save_sessions();
            return None;
        }
        let last_seen = entry.get("lastSeenAt").and_then(|v| v.as_str()).and_then(parse_iso).unwrap_or(now);
        if now - last_seen >= SESSION_TOUCH_AFTER_SECONDS {
            let mut updated = entry;
            updated.set("lastSeenAt", s(now_iso()));
            if expires - now < SESSION_TTL_SECONDS - SESSION_RENEW_AFTER_SECONDS {
                updated.set("expiresAt", s(crate::crypto::iso_from_unix(now + SESSION_TTL_SECONDS)));
            }
            self.sessions.insert(key, updated);
            let _ = self.save_sessions();
        }
        Some(account_id)
    }

    pub fn delete_session(&mut self, token: &str) -> bool {
        if token.is_empty() {
            return false;
        }
        let key = hex_encode(&sha256(token.as_bytes()));
        let existed = self.sessions.remove(&key).is_some();
        if existed {
            let _ = self.save_sessions();
        }
        existed
    }

    pub fn delete_sessions_for_account(&mut self, account_id: &str) {
        let before = self.sessions.len();
        self.sessions.retain(|_, entry| entry.get("accountId").and_then(|v| v.as_str()) != Some(account_id));
        if self.sessions.len() != before {
            let _ = self.save_sessions();
        }
    }

    // ── Library state ────────────────────────────────────────────────────────
    fn state_path(&self, account_id: &str) -> PathBuf {
        self.accounts_root.join(account_id).join("state.json")
    }

    pub fn load_state(&self, account_id: &str) -> Value {
        ensure_state(read_json(&self.state_path(account_id)))
    }

    fn save_state(&self, account_id: &str, state: &Value) -> Result<(), AppError> {
        atomic_write_json(&self.state_path(account_id), state)
    }

    pub fn library_snapshot(&self, account_id: &str) -> Value {
        self.load_state(account_id)
    }

    pub fn toggle_like(&mut self, account_id: &str, raw_track: &Value, desired: Option<bool>, client_time: Option<f64>) -> Result<(Value, bool), AppError> {
        let track = track_from_local(raw_track)?;
        let id = track.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let mut state = self.load_state(account_id);
        let key = format!("track:{}", id);
        if is_stale(&state, &key, client_time) {
            let active = has_track(&state, "liked", &id);
            return Ok((state, active));
        }
        let was_liked = has_track(&state, "liked", &id);
        let active = desired.unwrap_or(!was_liked);
        let changed = active != was_liked;
        if changed {
            if let Some(liked) = state.get_mut("liked").and_then(|v| v.as_arr_mut()) {
                if active {
                    let mut item = track;
                    item.set("addedAt", s(now_iso()));
                    liked.insert(0, item);
                } else {
                    liked.retain(|item| item.get("id").and_then(|v| v.as_str()) != Some(id.as_str()));
                }
            }
            if active {
                if let Some(disliked) = state.get_mut("disliked").and_then(|v| v.as_arr_mut()) {
                    disliked.retain(|item| item.get("id").and_then(|v| v.as_str()) != Some(id.as_str()));
                }
            }
        }
        stamp_clock(&mut state, &key, client_time);
        sync_disliked_playlist(&mut state);
        self.save_state(account_id, &state)?;
        Ok((state, active))
    }

    pub fn toggle_dislike(&mut self, account_id: &str, raw_track: &Value, desired: Option<bool>, client_time: Option<f64>) -> Result<(Value, bool), AppError> {
        let track = track_from_local(raw_track)?;
        let id = track.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let mut state = self.load_state(account_id);
        let key = format!("track:{}", id);
        if is_stale(&state, &key, client_time) {
            let active = has_track(&state, "disliked", &id);
            return Ok((state, active));
        }
        let was_disliked = has_track(&state, "disliked", &id);
        let active = desired.unwrap_or(!was_disliked);
        let changed = active != was_disliked;
        if changed {
            if let Some(disliked) = state.get_mut("disliked").and_then(|v| v.as_arr_mut()) {
                if active {
                    let mut item = track;
                    item.set("addedAt", s(now_iso()));
                    disliked.insert(0, item);
                } else {
                    disliked.retain(|item| item.get("id").and_then(|v| v.as_str()) != Some(id.as_str()));
                }
            }
            if active {
                if let Some(liked) = state.get_mut("liked").and_then(|v| v.as_arr_mut()) {
                    liked.retain(|item| item.get("id").and_then(|v| v.as_str()) != Some(id.as_str()));
                }
            }
        }
        stamp_clock(&mut state, &key, client_time);
        sync_disliked_playlist(&mut state);
        self.save_state(account_id, &state)?;
        Ok((state, active))
    }

    pub fn toggle_album(&mut self, account_id: &str, raw_album: &Value, desired: Option<bool>, client_time: Option<f64>) -> Result<(Value, bool), AppError> {
        if raw_album.as_obj().is_none() {
            return Err(AppError::bad_request("album must be an object"));
        }
        let album_id = text_value(raw_album.get("id")).trim().chars().take(128).collect::<String>();
        let mut title = text_value(raw_album.get("title")).trim().to_string();
        if title.is_empty() {
            title = text_value(raw_album.get("name")).trim().to_string();
        }
        if album_id.is_empty() || title.is_empty() {
            return Err(AppError::bad_request("album needs an id and a title"));
        }
        let thumb = {
            let mut value = text_value(raw_album.get("thumbnail"));
            if value.is_empty() { value = text_value(raw_album.get("thumbnailUrl")); }
            value.chars().take(1000).collect::<String>()
        };
        let item = obj(vec![
            ("type", s("album")),
            ("id", s(album_id.clone())),
            ("title", s(title.chars().take(300).collect::<String>())),
            ("artist", s(text_value(raw_album.get("artist")).chars().take(300).collect::<String>())),
            ("artists", raw_album.get("artists").and_then(|v| v.as_arr()).map(|v| arr(v.clone())).unwrap_or_else(|| arr(vec![]))),
            ("thumbnail", s(thumb.clone())),
            ("thumbnailUrl", s(thumb)),
            ("year", s(text_value(raw_album.get("year")).chars().take(8).collect::<String>())),
            ("trackCount", n(raw_album.get("trackCount").and_then(|v| v.as_i64_loose()).unwrap_or(0).max(0) as f64)),
        ]);
        let mut state = self.load_state(account_id);
        let key = format!("album:{}", album_id);
        let was_saved = state.get("savedAlbums").and_then(|v| v.as_arr()).map(|saved| saved.iter().any(|entry| entry.get("id").and_then(|v| v.as_str()) == Some(album_id.as_str()))).unwrap_or(false);
        if is_stale(&state, &key, client_time) {
            return Ok((state, was_saved));
        }
        let active = desired.unwrap_or(!was_saved);
        if active != was_saved {
            if let Some(saved) = state.get_mut("savedAlbums").and_then(|v| v.as_arr_mut()) {
                if active {
                    saved.insert(0, item);
                } else {
                    saved.retain(|entry| entry.get("id").and_then(|v| v.as_str()) != Some(album_id.as_str()));
                }
            }
        }
        stamp_clock(&mut state, &key, client_time);
        self.save_state(account_id, &state)?;
        Ok((state, active))
    }

    pub fn toggle_artist(&mut self, account_id: &str, raw_artist: &Value, desired: Option<bool>, client_time: Option<f64>) -> Result<(Value, bool), AppError> {
        if raw_artist.as_obj().is_none() {
            return Err(AppError::bad_request("artist must be an object"));
        }
        let artist_id = text_value(raw_artist.get("id")).trim().chars().take(128).collect::<String>();
        let mut name = text_value(raw_artist.get("title")).trim().to_string();
        if name.is_empty() {
            name = text_value(raw_artist.get("name")).trim().to_string();
        }
        if artist_id.is_empty() || name.is_empty() {
            return Err(AppError::bad_request("artist needs an id and a name"));
        }
        let thumb = text_value(raw_artist.get("thumbnail")).chars().take(1000).collect::<String>();
        let item = obj(vec![
            ("type", s("artist")),
            ("id", s(artist_id.clone())),
            ("title", s(name.chars().take(200).collect::<String>())),
            ("name", s(name.chars().take(200).collect::<String>())),
            ("thumbnail", s(thumb.clone())),
            ("thumbnailUrl", s(thumb)),
        ]);
        let mut state = self.load_state(account_id);
        let key = format!("artist:{}", artist_id);
        let was_saved = state.get("savedArtists").and_then(|v| v.as_arr()).map(|saved| saved.iter().any(|entry| entry.get("id").and_then(|v| v.as_str()) == Some(artist_id.as_str()))).unwrap_or(false);
        if is_stale(&state, &key, client_time) {
            return Ok((state, was_saved));
        }
        let active = desired.unwrap_or(!was_saved);
        if active != was_saved {
            if let Some(saved) = state.get_mut("savedArtists").and_then(|v| v.as_arr_mut()) {
                if active {
                    saved.insert(0, item);
                } else {
                    saved.retain(|entry| entry.get("id").and_then(|v| v.as_str()) != Some(artist_id.as_str()));
                }
            }
        }
        stamp_clock(&mut state, &key, client_time);
        self.save_state(account_id, &state)?;
        Ok((state, active))
    }

    pub fn add_recent(&mut self, account_id: &str, raw_track: &Value, context: Option<&Value>) -> Result<Value, AppError> {
        let mut track = track_from_local(raw_track)?;
        let id = track.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
        track.set("playedAt", s(now_iso()));
        if let Some(ctx) = context {
            let title = text_value(ctx.get("title"));
            if ctx.as_obj().is_some() && !title.is_empty() {
                track.set("context", obj(vec![
                    ("type", s(text_value(ctx.get("type")).chars().take(32).collect::<String>())),
                    ("id", s(text_value(ctx.get("id")).chars().take(128).collect::<String>())),
                    ("title", s(title.chars().take(200).collect::<String>())),
                ]));
            }
        }
        let mut state = self.load_state(account_id);
        if let Some(recent) = state.get_mut("recent").and_then(|v| v.as_arr_mut()) {
            recent.retain(|item| item.get("id").and_then(|v| v.as_str()) != Some(id.as_str()));
            recent.insert(0, track.clone());
            recent.truncate(MAX_RECENT);
        }
        self.save_state(account_id, &state)?;
        Ok(track)
    }

    pub fn add_recent_search(&mut self, account_id: &str, query: &str) -> Result<Vec<String>, AppError> {
        let clean = query.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(120).collect::<String>();
        let mut state = self.load_state(account_id);
        if !clean.is_empty() {
            if let Some(searches) = state.get_mut("recentSearches").and_then(|v| v.as_arr_mut()) {
                let folded = clean.to_lowercase();
                searches.retain(|item| item.as_str().unwrap_or("").to_lowercase() != folded);
                searches.insert(0, s(clean));
                searches.truncate(MAX_SEARCHES);
            }
            self.save_state(account_id, &state)?;
        }
        Ok(state.get("recentSearches").and_then(|v| v.as_arr()).map(|items| items.iter().filter_map(|item| item.as_str().map(|v| v.to_string())).collect()).unwrap_or_default())
    }

    pub fn clear_recent_searches(&mut self, account_id: &str) -> Result<(), AppError> {
        let mut state = self.load_state(account_id);
        state.set("recentSearches", arr(vec![]));
        self.save_state(account_id, &state)
    }

    fn refresh_playlist(playlist: &mut Value) {
        let tracks = playlist.get("tracks").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        let thumb = tracks.first().and_then(|track| track.get("thumbnail")).and_then(|v| v.as_str()).unwrap_or("").to_string();
        playlist.set("trackCount", n(tracks.len() as f64));
        playlist.set("thumbnail", s(thumb.clone()));
        playlist.set("thumbnailUrl", s(thumb));
        playlist.set("updatedAt", s(now_iso()));
    }

    fn playlist_index(state: &Value, playlist_id: &str) -> Option<usize> {
        state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.iter().position(|item| item.get("id").and_then(|v| v.as_str()) == Some(playlist_id)))
    }

    pub fn create_playlist(&mut self, account_id: &str, name: &str, description: &str, raw_track: Option<&Value>, client_id: Option<&str>, client_time: Option<f64>) -> Result<Value, AppError> {
        let clean_name = clean_playlist_name(name)?;
        let clean_description = description.trim().chars().take(1000).collect::<String>();
        let playlist_id = match client_id {
            Some(raw) if !raw.trim().is_empty() => {
                let clean = valid_id(raw, "playlist id")?;
                if !clean.starts_with("local-") || clean.len() > 64 {
                    return Err(AppError::bad_request("invalid playlist id"));
                }
                clean
            }
            _ => format!("local-{}", &hex_encode(&random_bytes(6))[..12]),
        };
        let key = format!("playlist:{}", playlist_id);
        let mut state = self.load_state(account_id);
        if is_stale(&state, &key, client_time) {
            let existing = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.iter().find(|item| item.get("id").and_then(|v| v.as_str()) == Some(playlist_id.as_str()))).cloned().unwrap_or(Value::Null);
            return Ok(existing);
        }
        if let Some(existing) = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.iter().find(|item| item.get("id").and_then(|v| v.as_str()) == Some(playlist_id.as_str()))).cloned() {
            stamp_clock(&mut state, &key, client_time);
            self.save_state(account_id, &state)?;
            return Ok(existing);
        }
        let stamp = now_iso();
        let mut playlist = obj(vec![
            ("type", s("playlist")),
            ("id", s(playlist_id)),
            ("title", s(clean_name.clone())),
            ("name", s(clean_name)),
            ("description", s(clean_description.chars().take(300).collect::<String>())),
            ("author", s("You")),
            ("thumbnail", s("")),
            ("thumbnailUrl", s("")),
            ("trackCount", n(0)),
            ("tracks", arr(vec![])),
            ("createdAt", s(stamp.clone())),
            ("updatedAt", s(stamp.clone())),
            ("local", b(true)),
        ]);
        if let Some(raw) = raw_track {
            if !raw.is_null() {
                let mut track = track_from_local(raw)?;
                track.set("addedAt", s(stamp));
                playlist.set("tracks", arr(vec![track]));
                Self::refresh_playlist(&mut playlist);
            }
        }
        if let Some(playlists) = state.get_mut("playlists").and_then(|v| v.as_arr_mut()) {
            playlists.insert(0, playlist.clone());
        }
        stamp_clock(&mut state, &key, client_time);
        self.save_state(account_id, &state)?;
        Ok(playlist)
    }

    pub fn update_playlist(&mut self, account_id: &str, playlist_id: &str, name: Option<&str>, description: Option<&str>, client_time: Option<f64>) -> Result<Value, AppError> {
        if playlist_id == DISLIKED_PLAYLIST_ID {
            return Err(AppError::bad_request("Disliked Songs is managed by the dislike button"));
        }
        let mut state = self.load_state(account_id);
        let key = format!("playlist:{}", playlist_id);
        let existing = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.iter().find(|item| item.get("id").and_then(|v| v.as_str()) == Some(playlist_id))).cloned();
        if is_stale(&state, &key, client_time) {
            return Ok(existing.unwrap_or(Value::Null));
        }
        let index = Self::playlist_index(&state, playlist_id).ok_or_else(|| AppError::not_found("playlist not found"))?;
        let mut playlist = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.get(index)).cloned().ok_or_else(|| AppError::not_found("playlist not found"))?;
        if let Some(value) = name {
            let clean = clean_playlist_name(value)?;
            playlist.set("title", s(clean.clone()));
            playlist.set("name", s(clean));
        }
        if let Some(value) = description {
            playlist.set("description", s(value.trim().chars().take(300).collect::<String>()));
        }
        playlist.set("updatedAt", s(now_iso()));
        if let Some(items) = state.get_mut("playlists").and_then(|v| v.as_arr_mut()) {
            items[index] = playlist.clone();
        }
        stamp_clock(&mut state, &key, client_time);
        self.save_state(account_id, &state)?;
        Ok(playlist)
    }

    pub fn delete_playlist(&mut self, account_id: &str, playlist_id: &str, client_time: Option<f64>) -> Result<(), AppError> {
        if playlist_id == DISLIKED_PLAYLIST_ID {
            return Err(AppError::bad_request("Disliked Songs can not be deleted"));
        }
        let mut state = self.load_state(account_id);
        let key = format!("playlist:{}", playlist_id);
        if is_stale(&state, &key, client_time) {
            return Ok(());
        }
        let index = match Self::playlist_index(&state, playlist_id) {
            Some(index) => index,
            None if client_time.is_some() => return Ok(()),
            None => return Err(AppError::not_found("playlist not found")),
        };
        if let Some(items) = state.get_mut("playlists").and_then(|v| v.as_arr_mut()) {
            items.remove(index);
        }
        stamp_clock(&mut state, &key, client_time);
        self.save_state(account_id, &state)
    }

    pub fn add_to_playlist(&mut self, account_id: &str, playlist_id: &str, raw_track: &Value, position: Option<i64>, client_time: Option<f64>) -> Result<Value, AppError> {
        if playlist_id == DISLIKED_PLAYLIST_ID {
            return Err(AppError::bad_request("Use Dislike song to add songs to Disliked Songs"));
        }
        let mut track = track_from_local(raw_track)?;
        track.set("addedAt", s(now_iso()));
        let mut state = self.load_state(account_id);
        let key = format!("playlist:{}", playlist_id);
        let existing = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.iter().find(|item| item.get("id").and_then(|v| v.as_str()) == Some(playlist_id))).cloned();
        if is_stale(&state, &key, client_time) {
            return Ok(existing.unwrap_or(Value::Null));
        }
        let index = Self::playlist_index(&state, playlist_id).ok_or_else(|| AppError::not_found("playlist not found"))?;
        let mut playlist = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.get(index)).cloned().ok_or_else(|| AppError::not_found("playlist not found"))?;
        let mut tracks = playlist.get("tracks").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        match position {
            Some(at) => {
                let at = at.max(0).min(tracks.len() as i64) as usize;
                tracks.insert(at, track);
            }
            None => tracks.push(track),
        }
        playlist.set("tracks", arr(tracks));
        Self::refresh_playlist(&mut playlist);
        if let Some(items) = state.get_mut("playlists").and_then(|v| v.as_arr_mut()) {
            items[index] = playlist.clone();
        }
        stamp_clock(&mut state, &key, client_time);
        self.save_state(account_id, &state)?;
        Ok(playlist)
    }

    pub fn remove_from_playlist(&mut self, account_id: &str, playlist_id: &str, video_id: &str, index: Option<i64>, client_time: Option<f64>) -> Result<Value, AppError> {
        let mut state = self.load_state(account_id);
        let key = format!("playlist:{}", playlist_id);
        let existing = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.iter().find(|item| item.get("id").and_then(|v| v.as_str()) == Some(playlist_id))).cloned();
        if is_stale(&state, &key, client_time) {
            return Ok(existing.unwrap_or(Value::Null));
        }
        if playlist_id == DISLIKED_PLAYLIST_ID {
            let mut disliked = state.get("disliked").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
            let mut removed = false;
            if let Some(at) = index {
                if at >= 0 && (at as usize) < disliked.len() {
                    let matches = video_id.is_empty() || disliked[at as usize].get("id").and_then(|v| v.as_str()) == Some(video_id);
                    if matches {
                        disliked.remove(at as usize);
                        removed = true;
                    }
                }
            }
            if !removed {
                if let Some(pos) = disliked.iter().position(|track| track.get("id").and_then(|v| v.as_str()) == Some(video_id)) {
                    disliked.remove(pos);
                    removed = true;
                }
            }
            if !removed {
                return Err(AppError::not_found("track not in playlist"));
            }
            state.set("disliked", arr(disliked));
            sync_disliked_playlist(&mut state);
            stamp_clock(&mut state, &key, client_time);
            self.save_state(account_id, &state)?;
            let playlist = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.iter().find(|item| item.get("id").and_then(|v| v.as_str()) == Some(DISLIKED_PLAYLIST_ID))).cloned().unwrap_or(Value::Null);
            return Ok(playlist);
        }
        let playlist_pos = Self::playlist_index(&state, playlist_id).ok_or_else(|| AppError::not_found("playlist not found"))?;
        let mut playlist = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.get(playlist_pos)).cloned().ok_or_else(|| AppError::not_found("playlist not found"))?;
        let mut tracks = playlist.get("tracks").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        let mut removed = false;
        if let Some(at) = index {
            if at >= 0 && (at as usize) < tracks.len() {
                let matches = video_id.is_empty() || tracks[at as usize].get("id").and_then(|v| v.as_str()) == Some(video_id);
                if matches {
                    tracks.remove(at as usize);
                    removed = true;
                }
            }
        }
        if !removed {
            if let Some(pos) = tracks.iter().position(|track| track.get("id").and_then(|v| v.as_str()) == Some(video_id)) {
                tracks.remove(pos);
                removed = true;
            }
        }
        if !removed {
            return Err(AppError::not_found("track not in playlist"));
        }
        playlist.set("tracks", arr(tracks));
        Self::refresh_playlist(&mut playlist);
        if let Some(items) = state.get_mut("playlists").and_then(|v| v.as_arr_mut()) {
            items[playlist_pos] = playlist.clone();
        }
        stamp_clock(&mut state, &key, client_time);
        self.save_state(account_id, &state)?;
        Ok(playlist)
    }

    pub fn reorder_playlist(&mut self, account_id: &str, playlist_id: &str, from_pos: i64, to_pos: i64, client_time: Option<f64>) -> Result<Value, AppError> {
        if playlist_id == DISLIKED_PLAYLIST_ID {
            return Err(AppError::bad_request("Disliked Songs can not be reordered"));
        }
        let mut state = self.load_state(account_id);
        let key = format!("playlist:{}", playlist_id);
        let existing = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.iter().find(|item| item.get("id").and_then(|v| v.as_str()) == Some(playlist_id))).cloned();
        if is_stale(&state, &key, client_time) {
            return Ok(existing.unwrap_or(Value::Null));
        }
        let playlist_pos = Self::playlist_index(&state, playlist_id).ok_or_else(|| AppError::not_found("playlist not found"))?;
        let mut playlist = state.get("playlists").and_then(|v| v.as_arr()).and_then(|items| items.get(playlist_pos)).cloned().ok_or_else(|| AppError::not_found("playlist not found"))?;
        let mut tracks = playlist.get("tracks").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        if from_pos < 0 || to_pos < 0 || from_pos as usize >= tracks.len() || to_pos as usize >= tracks.len() {
            return Err(AppError::bad_request("position out of range"));
        }
        let track = tracks.remove(from_pos as usize);
        tracks.insert(to_pos as usize, track);
        playlist.set("tracks", arr(tracks));
        Self::refresh_playlist(&mut playlist);
        if let Some(items) = state.get_mut("playlists").and_then(|v| v.as_arr_mut()) {
            items[playlist_pos] = playlist.clone();
        }
        stamp_clock(&mut state, &key, client_time);
        self.save_state(account_id, &state)?;
        Ok(playlist)
    }

    pub fn get_player(&self, account_id: &str) -> Value {
        self.load_state(account_id).get("player").cloned().unwrap_or_else(default_player)
    }

    pub fn save_player(&mut self, account_id: &str, raw: &Value) -> Result<Value, AppError> {
        if raw.as_obj().is_none() {
            return Err(AppError::bad_request("player state must be an object"));
        }
        let mut state = self.load_state(account_id);
        let mut player = state.get("player").cloned().unwrap_or_else(default_player);
        let client_time = raw.get("client_time").or_else(|| raw.get("updated_at")).and_then(|value| value.as_f64_loose()).filter(|value| value.is_finite() && *value > 0.0);
        let key = "player";
        if is_stale(&state, key, client_time) {
            return Ok(player);
        }
        if let Some(raw_tracks) = raw.get("tracks").and_then(|v| v.as_arr()) {
            let mut cleaned = Vec::new();
            for item in raw_tracks.iter().take(500) {
                if let Ok(track) = track_from_local(item) {
                    cleaned.push(track);
                }
            }
            let len = cleaned.len();
            player.set("tracks", arr(cleaned));
            let index = raw.get("index").and_then(|v| v.as_i64_loose()).unwrap_or(-1);
            player.set("index", n(if index >= 0 && (index as usize) < len { index as f64 } else { -1.0 }));
            if let Some(order) = raw.get("order").and_then(|v| v.as_arr()) {
                let values: Vec<Value> = order.iter().filter_map(|v| v.as_i64_loose()).filter(|v| *v >= 0 && (*v as usize) < len).take(500).map(|v| n(v as f64)).collect();
                player.set("order", arr(values));
            }
        }
        if let Some(value) = raw.get("shuffle").and_then(|v| v.as_bool()) {
            player.set("shuffle", b(value));
        }
        if let Some(value) = raw.get("repeat").and_then(|v| v.as_str()) {
            if value == "off" || value == "all" || value == "one" {
                player.set("repeat", s(value));
            }
        }
        if let Some(source) = raw.get("source").filter(|v| v.as_obj().is_some()) {
            player.set("source", obj(vec![
                ("type", s(text_value(source.get("type")).chars().take(32).collect::<String>())),
                ("id", s(text_value(source.get("id")).chars().take(128).collect::<String>())),
                ("title", s(text_value(source.get("title")).chars().take(200).collect::<String>())),
            ]));
        }
        if let Some(position) = raw.get("position").and_then(|v| v.as_f64_loose()) {
            player.set("position", n(position.max(0.0).min(24.0 * 3600.0)));
        }
        if let Some(volume) = raw.get("volume").and_then(|v| v.as_f64_loose()) {
            player.set("volume", n(volume.max(0.0).min(1.0)));
        }
        stamp_clock(&mut state, key, client_time);
        state.set("player", player.clone());
        self.save_state(account_id, &state)?;
        Ok(player)
    }

    pub fn search_library(&self, account_id: &str, query: &str) -> Value {
        let state = self.load_state(account_id);
        let q = query.trim().to_lowercase();
        let playlists = state.get("playlists").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        let albums = state.get("savedAlbums").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        let artists = state.get("savedArtists").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        let liked = state.get("liked").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        let recent = state.get("recent").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        if q.is_empty() {
            return obj(vec![
                ("playlists", arr(playlists)),
                ("albums", arr(albums)),
                ("artists", arr(artists)),
                ("tracks", arr(liked)),
            ]);
        }
        let contains = |item: &Value, fields: &[&str]| -> bool {
            fields.iter().any(|field| match item.get(field) {
                Some(Value::Str(text)) => text.to_lowercase().contains(&q),
                Some(Value::Arr(items)) => items.iter().any(|entry| text_value(entry.get("name")).to_lowercase().contains(&q)),
                _ => false,
            })
        };
        let playlist_hits: Vec<Value> = playlists.into_iter().filter(|item| contains(item, &["title", "name", "description"])).collect();
        let album_hits: Vec<Value> = albums.into_iter().filter(|item| contains(item, &["title", "name", "artist", "artists"])).collect();
        let artist_hits: Vec<Value> = artists.into_iter().filter(|item| contains(item, &["title", "name"])).collect();
        let mut seen: Vec<String> = Vec::new();
        let mut track_hits: Vec<Value> = Vec::new();
        for track in liked.into_iter().chain(recent.into_iter()) {
            let id = track.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
            if id.is_empty() || seen.iter().any(|item| item == &id) {
                continue;
            }
            seen.push(id);
            if contains(&track, &["title", "artist", "artists", "album"]) {
                track_hits.push(track);
            }
        }
        obj(vec![
            ("playlists", arr(playlist_hits)),
            ("albums", arr(album_hits)),
            ("artists", arr(artist_hits)),
            ("tracks", arr(track_hits)),
        ])
    }

    pub fn playlist_summary(playlist: &Value) -> Value {
        let mut summary = match playlist {
            Value::Obj(map) => {
                let mut clone = map.clone();
                clone.remove("tracks");
                Value::Obj(clone)
            }
            _ => obj(vec![]),
        };
        let tracks = playlist.get("tracks").and_then(|v| v.as_arr()).cloned().unwrap_or_default();
        summary.set("trackCount", n(tracks.len() as f64));
        let mut thumb = summary.get("thumbnail").and_then(|v| v.as_str()).unwrap_or("").to_string();
        if thumb.is_empty() {
            thumb = tracks.first().and_then(|track| track.get("thumbnail")).and_then(|v| v.as_str()).unwrap_or("").to_string();
        }
        summary.set("thumbnail", s(thumb.clone()));
        summary.set("thumbnailUrl", s(thumb));
        summary
    }
}

fn decode_base64(input: &str) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    let mut buffer: u32 = 0;
    let mut bits = 0u32;
    for ch in input.bytes() {
        let value = match ch {
            b'A'..=b'Z' => ch - b'A',
            b'a'..=b'z' => ch - b'a' + 26,
            b'0'..=b'9' => ch - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            b'=' | b'\n' | b'\r' | b' ' | b'\t' => continue,
            _ => return None,
        };
        buffer = (buffer << 6) | value as u32;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push(((buffer >> bits) & 0xff) as u8);
        }
    }
    Some(out)
}

fn public_account(account: &Value) -> Value {
    let has_password = account.get("passwordHash").and_then(|v| v.as_str()).map(|v| !v.is_empty()).unwrap_or(false);
    let mut clone = match account {
        Value::Obj(map) => {
            let mut map = map.clone();
            map.remove("passwordHash");
            Value::Obj(map)
        }
        _ => obj(vec![]),
    };
    clone.set("hasPassword", b(has_password));
    clone
}
