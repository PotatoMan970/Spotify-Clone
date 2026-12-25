use std::collections::BTreeMap;
use std::time::{SystemTime, UNIX_EPOCH};

use crate::crypto::{base64url_encode, hex_encode, random_bytes};
use crate::error::AppError;
use crate::json::{arr, b, n, obj, s, Value};
use crate::models::track_from_local;

const CODE_ALPHABET: &[u8] = b"ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
const CODE_LENGTH: usize = 6;
const MAX_MEMBERS: usize = 24;
const MAX_QUEUE: usize = 500;
const MAX_NAME: usize = 32;
const OWNER_TTL_MS: i64 = 600_000;
const MEMBER_TTL_MS: i64 = 180_000;
const JAM_IDLE_TTL_MS: i64 = 12 * 3600 * 1000;
const ONLINE_WINDOW_MS: i64 = 15_000;

fn now_ms() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|value| value.as_millis() as i64).unwrap_or(0)
}

fn clean_name(value: &str, fallback: &str) -> String {
    let name = value.split_whitespace().collect::<Vec<_>>().join(" ");
    let name = if name.is_empty() { fallback.to_string() } else { name };
    name.chars().take(MAX_NAME).collect()
}

fn track_duration(track: Option<&Value>) -> f64 {
    track.and_then(|value| value.get("duration")).and_then(|value| value.as_f64_loose()).unwrap_or(0.0).max(0.0)
}

fn clamp_position(track: Option<&Value>, position: f64) -> f64 {
    let mut value = if position.is_finite() { position.max(0.0) } else { 0.0 };
    let duration = track_duration(track);
    if duration > 0.0 {
        value = value.min((duration - 0.05).max(0.0));
    }
    (value * 1000.0).round() / 1000.0
}

#[derive(Clone)]
struct JamMember {
    id: String,
    name: String,
    role: String,
    token: String,
    joined_at: i64,
    last_seen: i64,
}

struct Jam {
    code: String,
    owner_id: String,
    created_at_ms: i64,
    updated_at_ms: i64,
    revision: i64,
    queue: Vec<Value>,
    index: i64,
    playing: bool,
    base_position: f64,
    members: BTreeMap<String, JamMember>,
    member_order: Vec<String>,
    tokens: BTreeMap<String, String>,
}

impl Jam {
    fn current_track(&self) -> Option<&Value> {
        if self.index >= 0 && (self.index as usize) < self.queue.len() {
            self.queue.get(self.index as usize)
        } else {
            None
        }
    }

    fn effective_position(&self, now_ms: i64) -> f64 {
        let mut position = self.base_position.max(0.0);
        if self.playing {
            if let Some(track) = self.current_track() {
                position += (now_ms - self.updated_at_ms).max(0) as f64 / 1000.0;
                let duration = track_duration(Some(track));
                if duration > 0.0 {
                    position = position.min(duration);
                }
            }
        }
        (position.max(0.0) * 1000.0).round() / 1000.0
    }

    fn settle(&mut self, now_ms: i64) -> f64 {
        let position = self.effective_position(now_ms);
        self.base_position = position;
        self.updated_at_ms = now_ms;
        position
    }
}

pub struct JamManager {
    jams: BTreeMap<String, Jam>,
}

impl JamManager {
    pub fn new() -> Self {
        Self { jams: BTreeMap::new() }
    }

    fn normalize_code(value: &str) -> String {
        let code: String = value.chars().filter(|ch| !ch.is_whitespace() && *ch != '-').map(|ch| ch.to_ascii_uppercase()).collect();
        if code.len() != CODE_LENGTH || !code.bytes().all(|ch| CODE_ALPHABET.contains(&ch)) {
            return String::new();
        }
        code
    }

    fn new_code(&self) -> Result<String, AppError> {
        for _ in 0..200 {
            let bytes = random_bytes(CODE_LENGTH);
            let code: String = bytes.iter().map(|byte| CODE_ALPHABET[(*byte as usize) % CODE_ALPHABET.len()] as char).collect();
            if !self.jams.contains_key(&code) {
                return Ok(code);
            }
        }
        Err(AppError::new(503, "No jam code is free right now. Try again."))
    }

    fn new_member(name: &str, role: &str, now: i64) -> JamMember {
        JamMember {
            id: format!("m-{}", hex_encode(&random_bytes(6))),
            name: name.to_string(),
            role: role.to_string(),
            token: base64url_encode(&random_bytes(24)),
            joined_at: now,
            last_seen: now,
        }
    }

    fn remove_member(jam: &mut Jam, member_id: &str) {
        if let Some(member) = jam.members.remove(member_id) {
            jam.tokens.remove(&member.token);
        }
        jam.member_order.retain(|id| id != member_id);
    }

    fn prune(&mut self) {
        let now = now_ms();
        let codes: Vec<String> = self.jams.keys().cloned().collect();
        for code in codes {
            let mut remove_jam = false;
            let mut stale: Vec<String> = Vec::new();
            if let Some(jam) = self.jams.get(&code) {
                if now - jam.updated_at_ms > JAM_IDLE_TTL_MS {
                    remove_jam = true;
                } else if let Some(owner) = jam.members.get(&jam.owner_id) {
                    if now - owner.last_seen > OWNER_TTL_MS {
                        remove_jam = true;
                    }
                }
                if !remove_jam {
                    for member_id in &jam.member_order {
                        if member_id == &jam.owner_id {
                            continue;
                        }
                        if let Some(member) = jam.members.get(member_id) {
                            if now - member.last_seen > MEMBER_TTL_MS {
                                stale.push(member_id.clone());
                            }
                        }
                    }
                }
            }
            if remove_jam {
                self.jams.remove(&code);
            } else if let Some(jam) = self.jams.get_mut(&code) {
                for member_id in stale {
                    Self::remove_member(jam, &member_id);
                }
            }
        }
    }

    fn get_code(&self, code: &str) -> Result<String, AppError> {
        let normalized = Self::normalize_code(code);
        if normalized.is_empty() || !self.jams.contains_key(&normalized) {
            return Err(AppError::not_found("Jam not found. Check the 6-character code."));
        }
        Ok(normalized)
    }

    fn auth(&self, code: &str, token: &str, owner_only: bool) -> Result<(String, String), AppError> {
        let normalized = self.get_code(code)?;
        let jam = self.jams.get(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        let value = token.trim();
        if value.is_empty() {
            return Err(AppError::unauthorized("Join the jam first. A jam token is required."));
        }
        let member_id = jam.tokens.get(value).cloned().ok_or_else(|| AppError::unauthorized("You are not in this jam."))?;
        let member = jam.members.get(&member_id).ok_or_else(|| AppError::unauthorized("You are not in this jam."))?;
        if owner_only && member.id != jam.owner_id {
            return Err(AppError::forbidden("Only the jam owner can control playback."));
        }
        Ok((normalized, member_id))
    }

    fn touch(&mut self, code: &str, member_id: &str, now: i64) {
        if let Some(jam) = self.jams.get_mut(code) {
            if let Some(member) = jam.members.get_mut(member_id) {
                member.last_seen = now;
            }
        }
    }

    fn bump(&mut self, code: &str, now: i64) {
        if let Some(jam) = self.jams.get_mut(code) {
            jam.revision += 1;
            jam.updated_at_ms = now;
        }
    }

    fn view(jam: &Jam, viewer_id: &str, now: i64) -> Value {
        let owner_name = jam.members.get(&jam.owner_id).map(|member| member.name.clone()).unwrap_or_else(|| "Owner".to_string());
        let viewer = jam.members.get(viewer_id);
        let mut members = Vec::new();
        for member_id in &jam.member_order {
            if let Some(member) = jam.members.get(member_id) {
                members.push(obj(vec![
                    ("id", s(member.id.clone())),
                    ("name", s(member.name.clone())),
                    ("role", s(member.role.clone())),
                    ("online", b(now - member.last_seen <= ONLINE_WINDOW_MS)),
                    ("joinedAt", n(member.joined_at as f64)),
                ]));
            }
        }
        let track = jam.current_track();
        let duration = track_duration(track);
        obj(vec![
            ("code", s(jam.code.clone())),
            ("owner", obj(vec![("id", s(jam.owner_id.clone())), ("name", s(owner_name))])),
            ("you", obj(vec![
                ("id", s(viewer.map(|m| m.id.clone()).unwrap_or_default())),
                ("name", s(viewer.map(|m| m.name.clone()).unwrap_or_default())),
                ("role", s(viewer.map(|m| m.role.clone()).unwrap_or_else(|| "guest".to_string()))),
            ])),
            ("members", arr(members)),
            ("queue", arr(jam.queue.clone())),
            ("index", n(jam.index as f64)),
            ("track", track.cloned().unwrap_or(Value::Null)),
            ("playing", b(jam.playing)),
            ("position", n(jam.effective_position(now))),
            ("duration", n(duration)),
            ("revision", n(jam.revision as f64)),
            ("serverNow", n(now as f64)),
            ("updatedAt", n(jam.updated_at_ms as f64)),
            ("createdAt", n(jam.created_at_ms as f64)),
        ])
    }

    fn view_for(&self, code: &str, member_id: &str, now: i64) -> Value {
        let jam = self.jams.get(code).expect("jam must exist");
        Self::view(jam, member_id, now)
    }

    pub fn create(&mut self, name: &str) -> Result<Value, AppError> {
        let now = now_ms();
        self.prune();
        let code = self.new_code()?;
        let owner = Self::new_member(&clean_name(name, "Host"), "owner", now);
        let token = owner.token.clone();
        let owner_id = owner.id.clone();
        let mut members = BTreeMap::new();
        members.insert(owner.id.clone(), owner);
        let mut tokens = BTreeMap::new();
        tokens.insert(token.clone(), owner_id.clone());
        let jam = Jam {
            code: code.clone(),
            owner_id: owner_id.clone(),
            created_at_ms: now,
            updated_at_ms: now,
            revision: 1,
            queue: Vec::new(),
            index: -1,
            playing: false,
            base_position: 0.0,
            members,
            member_order: vec![owner_id.clone()],
            tokens,
        };
        let view = Self::view(&jam, &owner_id, now);
        self.jams.insert(code.clone(), jam);
        Ok(obj(vec![
            ("jam", view),
            ("code", s(code)),
            ("token", s(token)),
            ("memberId", s(owner_id)),
            ("role", s("owner")),
        ]))
    }

    pub fn join(&mut self, code: &str, name: &str) -> Result<Value, AppError> {
        let now = now_ms();
        self.prune();
        let normalized = self.get_code(code)?;
        if self.jams.get(&normalized).map(|jam| jam.members.len() >= MAX_MEMBERS).unwrap_or(true) {
            return Err(AppError::new(409, "This jam is full."));
        }
        let guest = Self::new_member(&clean_name(name, "Guest"), "guest", now);
        let token = guest.token.clone();
        let guest_id = guest.id.clone();
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        jam.members.insert(guest.id.clone(), guest);
        jam.member_order.push(guest_id.clone());
        jam.tokens.insert(token.clone(), guest_id.clone());
        jam.revision += 1;
        jam.updated_at_ms = now;
        let view = Self::view(jam, &guest_id, now);
        Ok(obj(vec![
            ("jam", view),
            ("code", s(normalized)),
            ("token", s(token)),
            ("memberId", s(guest_id)),
            ("role", s("guest")),
        ]))
    }

    pub fn state(&mut self, code: &str, token: &str) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, false)?;
        self.touch(&normalized, &member_id, now);
        self.prune();
        let jam = self.jams.get(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if !jam.members.contains_key(&member_id) {
            return Err(AppError::unauthorized("You are not in this jam."));
        }
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn leave(&mut self, code: &str, token: &str) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, false)?;
        let owner_id = self.jams.get(&normalized).map(|jam| jam.owner_id.clone()).unwrap_or_default();
        if member_id == owner_id {
            self.jams.remove(&normalized);
            return Ok(obj(vec![("ended", b(true)), ("left", b(true)), ("code", s(normalized))]));
        }
        if let Some(jam) = self.jams.get_mut(&normalized) {
            Self::remove_member(jam, &member_id);
        }
        self.bump(&normalized, now);
        Ok(obj(vec![("ended", b(false)), ("left", b(true)), ("code", s(normalized))]))
    }

    pub fn end(&mut self, code: &str, token: &str) -> Result<Value, AppError> {
        let (normalized, _) = self.auth(code, token, true)?;
        self.jams.remove(&normalized);
        Ok(obj(vec![("ended", b(true)), ("code", s(normalized))]))
    }

    pub fn kick(&mut self, code: &str, token: &str, member_id: &str) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, actor_id) = self.auth(code, token, false)?;
        {
            let jam = self.jams.get(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
            let actor = jam.members.get(&actor_id).ok_or_else(|| AppError::unauthorized("You are not in this jam."))?;
            if actor.id != jam.owner_id {
                return Err(AppError::forbidden("Only the jam owner can remove listeners."));
            }
        }
        let target_id = member_id.trim();
        if target_id.is_empty() {
            return Err(AppError::bad_request("memberId is required"));
        }
        let owner_id = self.jams.get(&normalized).map(|jam| jam.owner_id.clone()).unwrap_or_default();
        if target_id == owner_id {
            return Err(AppError::bad_request("The jam owner cannot be removed."));
        }
        if !self.jams.get(&normalized).map(|jam| jam.members.contains_key(target_id)).unwrap_or(false) {
            return Err(AppError::not_found("That listener is not in this jam."));
        }
        if let Some(jam) = self.jams.get_mut(&normalized) {
            jam.settle(now);
            Self::remove_member(jam, target_id);
            jam.revision += 1;
            jam.updated_at_ms = now;
        }
        self.touch(&normalized, &actor_id, now);
        Ok(self.view_for(&normalized, &actor_id, now))
    }

    fn parse_tracks(raw: &Value) -> Result<Vec<Value>, AppError> {
        let items: Vec<&Value> = match raw {
            Value::Arr(items) => items.iter().collect(),
            Value::Obj(_) => vec![raw],
            _ => return Err(AppError::bad_request("track or tracks is required")),
        };
        let mut tracks = Vec::new();
        for item in items {
            let track = track_from_local(item).map_err(|err| AppError::bad_request(err.message))?;
            tracks.push(track);
        }
        Ok(tracks)
    }

    pub fn add_tracks(&mut self, code: &str, token: &str, raw_tracks: &Value, index: Option<i64>) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, false)?;
        let tracks = Self::parse_tracks(raw_tracks)?;
        if tracks.is_empty() {
            return Err(AppError::bad_request("No tracks were given."));
        }
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if jam.queue.len() + tracks.len() > MAX_QUEUE {
            return Err(AppError::bad_request(format!("This jam queue is limited to {} songs.", MAX_QUEUE)));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        let was_empty = jam.queue.is_empty();
        let had_current = jam.index >= 0 && (jam.index as usize) < jam.queue.len();
        jam.settle(now);
        let at = match index {
            None => jam.queue.len(),
            Some(value) => value.max(0).min(jam.queue.len() as i64) as usize,
        };
        let count = tracks.len();
        for (offset, track) in tracks.into_iter().enumerate() {
            jam.queue.insert(at + offset, track);
        }
        if was_empty {
            jam.index = 0;
            jam.base_position = 0.0;
            jam.playing = false;
        } else if had_current && at <= jam.index as usize {
            jam.index += count as i64;
        }
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn remove(&mut self, code: &str, token: &str, index: i64) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, false)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if index < 0 || index as usize >= jam.queue.len() {
            return Err(AppError::bad_request("index out of range"));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        let at = index as usize;
        let was_current = at as i64 == jam.index;
        jam.settle(now);
        jam.queue.remove(at);
        if jam.queue.is_empty() {
            jam.index = -1;
            jam.base_position = 0.0;
            jam.playing = false;
        } else if (at as i64) < jam.index {
            jam.index -= 1;
        } else if was_current {
            jam.index = at.min(jam.queue.len() - 1) as i64;
            jam.base_position = 0.0;
        }
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn move_track(&mut self, code: &str, token: &str, from_index: i64, to_index: i64) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, false)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if from_index < 0 || to_index < 0 || from_index as usize >= jam.queue.len() || to_index as usize >= jam.queue.len() {
            return Err(AppError::bad_request("position out of range"));
        }
        if from_index == to_index {
            return Ok(Self::view(jam, &member_id, now));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        jam.settle(now);
        let source = from_index as usize;
        let target = to_index as usize;
        let current = jam.index;
        let track = jam.queue.remove(source);
        jam.queue.insert(target, track);
        let mut next = current;
        if current == source as i64 {
            next = target as i64;
        } else if (source as i64) < current && current <= (target as i64) {
            next -= 1;
        } else if (target as i64) <= current && current < (source as i64) {
            next += 1;
        }
        jam.index = next;
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn replace_queue(&mut self, code: &str, token: &str, raw_tracks: &Value, index: Option<i64>, playing: bool, position: f64) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, true)?;
        let source = match raw_tracks {
            Value::Obj(_) => raw_tracks.get("tracks").unwrap_or(raw_tracks),
            _ => raw_tracks,
        };
        let tracks = Self::parse_tracks(source)?;
        if tracks.len() > MAX_QUEUE {
            return Err(AppError::bad_request(format!("This jam queue is limited to {} songs.", MAX_QUEUE)));
        }
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        jam.settle(now);
        jam.queue = tracks;
        if jam.queue.is_empty() {
            jam.index = -1;
            jam.base_position = 0.0;
            jam.playing = false;
        } else {
            let max = jam.queue.len() as i64 - 1;
            let at = index.unwrap_or(0).max(0).min(max);
            jam.index = at;
            jam.playing = playing;
            jam.base_position = clamp_position(jam.queue.get(at as usize), position);
        }
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    /// The jam owner's device controls the playback time. It reports the
    /// current audio time and play state; the server only stores them for the
    /// other listeners. This does not change the revision, so the jam page
    /// does not redraw on every report.
    pub fn sync_position(&mut self, code: &str, token: &str, position: f64, playing: Option<bool>) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, true)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if jam.index < 0 || jam.current_track().is_none() {
            return Err(AppError::bad_request("The queue is empty. Add a song first."));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        let track = jam.current_track().cloned();
        jam.base_position = clamp_position(track.as_ref(), position);
        if let Some(value) = playing {
            jam.playing = value;
        }
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    fn require_track(jam: &Jam) -> Result<Value, AppError> {
        if jam.queue.is_empty() {
            return Err(AppError::bad_request("The queue is empty. Add a song first."));
        }
        Ok(jam.queue.first().cloned().unwrap_or(Value::Null))
    }

    pub fn play(&mut self, code: &str, token: &str, position: Option<f64>) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, true)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if jam.queue.is_empty() {
            return Err(AppError::bad_request("The queue is empty. Add a song first."));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        let current = jam.settle(now);
        if jam.index < 0 || jam.index as usize >= jam.queue.len() {
            jam.index = 0;
        }
        let track = jam.current_track().cloned();
        let value = position.unwrap_or(current);
        let mut base = clamp_position(track.as_ref(), value);
        let duration = track_duration(track.as_ref());
        if duration > 0.0 && base >= (duration - 0.25).max(0.0) {
            base = 0.0;
        }
        jam.base_position = base;
        jam.playing = true;
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn pause(&mut self, code: &str, token: &str, position: Option<f64>) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, true)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        let current = jam.settle(now);
        let track = jam.current_track().cloned();
        jam.base_position = match position {
            Some(value) => clamp_position(track.as_ref(), value),
            None => clamp_position(track.as_ref(), current),
        };
        jam.playing = false;
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn seek(&mut self, code: &str, token: &str, position: f64) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, true)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if jam.index < 0 || jam.current_track().is_none() {
            return Err(AppError::bad_request("The queue is empty. Add a song first."));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        jam.settle(now);
        let track = jam.current_track().cloned();
        jam.base_position = clamp_position(track.as_ref(), position);
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn next(&mut self, code: &str, token: &str) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, true)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if jam.queue.is_empty() {
            return Err(AppError::bad_request("The queue is empty. Add a song first."));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        let current = jam.settle(now);
        if (jam.index + 1) < jam.queue.len() as i64 {
            jam.index += 1;
            jam.base_position = 0.0;
        } else if jam.index < 0 || jam.index as usize >= jam.queue.len() {
            jam.index = 0;
            jam.base_position = 0.0;
        } else {
            let track = jam.current_track().cloned();
            let duration = track_duration(track.as_ref());
            jam.base_position = if duration > 0.0 { duration } else { current };
            jam.playing = false;
        }
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn prev(&mut self, code: &str, token: &str) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, true)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if jam.queue.is_empty() {
            return Err(AppError::bad_request("The queue is empty. Add a song first."));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        let current = jam.settle(now);
        if current > 3.5 || jam.index <= 0 {
            jam.base_position = 0.0;
        } else {
            jam.index -= 1;
            jam.base_position = 0.0;
        }
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }

    pub fn jump(&mut self, code: &str, token: &str, index: i64, playing: bool) -> Result<Value, AppError> {
        let now = now_ms();
        let (normalized, member_id) = self.auth(code, token, true)?;
        let jam = self.jams.get_mut(&normalized).ok_or_else(|| AppError::not_found("Jam not found. Check the 6-character code."))?;
        if jam.queue.is_empty() {
            return Err(AppError::bad_request("The queue is empty. Add a song first."));
        }
        if index < 0 || index as usize >= jam.queue.len() {
            return Err(AppError::bad_request("index out of range"));
        }
        if let Some(member) = jam.members.get_mut(&member_id) {
            member.last_seen = now;
        }
        jam.settle(now);
        jam.index = index;
        jam.base_position = 0.0;
        jam.playing = playing;
        jam.revision += 1;
        jam.updated_at_ms = now;
        Ok(Self::view(jam, &member_id, now))
    }
}
