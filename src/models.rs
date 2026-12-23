use crate::error::AppError;
use crate::json::{arr, b, n, obj, s, Value};

pub fn valid_id(value: &str, label: &str) -> Result<String, AppError> {
    let text = value.trim();
    if text.len() < 2 || text.len() > 128 || !text.bytes().all(|ch| ch.is_ascii_alphanumeric() || ch == b'_' || ch == b'-') {
        return Err(AppError::bad_request(format!("invalid {}", label)));
    }
    Ok(text.to_string())
}

pub fn valid_video_id(value: &str) -> Result<String, AppError> {
    let text = value.trim();
    if text.len() < 6 || text.len() > 20 || !text.bytes().all(|ch| ch.is_ascii_alphanumeric() || ch == b'_' || ch == b'-') {
        return Err(AppError::bad_request("invalid video id"));
    }
    Ok(text.to_string())
}

pub fn clean_display_name(value: &str, label: &str) -> Result<String, AppError> {
    let name = value.split_whitespace().collect::<Vec<_>>().join(" ");
    if name.is_empty() {
        return Err(AppError::bad_request(format!("{} is required", label)));
    }
    if name.chars().count() > 40 {
        return Err(AppError::bad_request(format!("{} must be 40 characters or fewer", label)));
    }
    Ok(name)
}

fn normalize_artist_name(raw: &str) -> String {
    let mut name = raw.trim().to_string();
    for _ in 0..4 {
        let lower = name.to_ascii_lowercase();
        let mut changed = false;
        for suffix in [" - topic", "vevo", " official", " music"] {
            if lower.ends_with(suffix) && name.len() > suffix.len() {
                let cut = name.len() - suffix.len();
                name = name[..cut].trim().to_string();
                changed = true;
                break;
            }
        }
        if !changed {
            break;
        }
    }
    name
}

fn strip_noise_segments(input: &str) -> String {
    let noise = ["official", "audio", "video", "lyric", "visualizer", "visualiser", "m/v", "mv", "hd", "hq", "4k", "remaster", "explicit", "clean version", "color coded"];
    let chars: Vec<char> = input.chars().collect();
    let mut out = String::new();
    let mut index = 0;
    while index < chars.len() {
        let ch = chars[index];
        let close = match ch {
            '(' => Some(')'),
            '[' => Some(']'),
            '{' => Some('}'),
            '【' => Some('】'),
            _ => None,
        };
        if let Some(close) = close {
            if let Some(rel) = chars[index + 1..].iter().position(|item| *item == close) {
                let end = index + 1 + rel;
                let inner: String = chars[index + 1..end].iter().collect();
                let lower = inner.to_lowercase();
                let is_noise = noise.iter().any(|word| lower.contains(word)) && !lower.contains("feat") && !lower.contains("ft.");
                if is_noise {
                    index = end + 1;
                    continue;
                }
            }
        }
        out.push(ch);
        index += 1;
    }
    out
}

fn strip_noise_suffix(input: &str) -> String {
    let lower = input.to_lowercase();
    let phrases = ["official music video", "official lyric video", "official audio", "official video", "music video", "lyric video", "visualizer", "visualiser", "official", "audio", "video", "lyrics", "m/v", "mv"];
    for phrase in phrases {
        for sep in [" - ", " – ", " — ", " | ", ": "] {
            let needle = format!("{}{}", sep, phrase);
            if lower.ends_with(&needle) {
                let total = input.chars().count();
                let cut = needle.chars().count();
                if total > cut {
                    return input.chars().take(total - cut).collect::<String>().trim().to_string();
                }
            }
        }
    }
    input.to_string()
}

fn strip_artist_name(input: &str, artist: &str) -> String {
    let trimmed = input.trim();
    let candidate = artist.trim();
    if candidate.is_empty() {
        return trimmed.to_string();
    }
    let cand_len = candidate.chars().count();
    let chars: Vec<char> = trimmed.chars().collect();
    let cand_lower = candidate.to_lowercase();
    if chars.len() > cand_len {
        let prefix: String = chars[..cand_len].iter().collect();
        if prefix.to_lowercase() == cand_lower {
            let rest: String = chars[cand_len..].iter().collect();
            let rest = rest.trim_start();
            for sep in ["-", "–", "—", ":", "|", "•", "/"] {
                if let Some(after) = rest.strip_prefix(sep) {
                    let after = after.trim();
                    if !after.is_empty() {
                        return after.to_string();
                    }
                }
            }
        }
        let suffix: String = chars[chars.len() - cand_len..].iter().collect();
        if suffix.to_lowercase() == cand_lower {
            let body: String = chars[..chars.len() - cand_len].iter().collect();
            let body = body.trim_end();
            for sep in ["-", "–", "—", ":", "|", "•", "/"] {
                if let Some(before) = body.strip_suffix(sep) {
                    let before = before.trim();
                    if !before.is_empty() {
                        return before.to_string();
                    }
                }
            }
        }
    }
    trimmed.to_string()
}

pub fn clean_track_title(raw_title: &str, artist_candidates: &[String]) -> String {
    let original = raw_title.trim();
    if original.is_empty() {
        return String::new();
    }
    let mut title = strip_noise_segments(original);
    title = strip_noise_suffix(title.trim());
    for candidate in artist_candidates {
        let normalized = normalize_artist_name(candidate);
        for variant in [normalized.as_str(), candidate.trim()] {
            let stripped = strip_artist_name(&title, variant);
            if stripped != title.trim() {
                title = stripped;
                break;
            }
        }
    }
    let title = title.split_whitespace().collect::<Vec<_>>().join(" ");
    let title = title.trim_matches(|ch: char| ch.is_whitespace() || "-–—:|•/".contains(ch)).to_string();
    if title.is_empty() { original.to_string() } else { title }
}

pub fn parse_duration(value: Option<&Value>) -> f64 {
    match value {
        Some(Value::Num(number)) if number.is_finite() => number.max(0.0),
        Some(Value::Str(text)) => {
            let trimmed = text.trim();
            if let Ok(number) = trimmed.parse::<f64>() {
                return number.max(0.0);
            }
            let parts: Vec<&str> = trimmed.split(':').collect();
            if parts.len() == 2 || parts.len() == 3 {
                let mut total = 0.0;
                for part in parts {
                    let number = part.trim().parse::<f64>().unwrap_or(0.0);
                    total = total * 60.0 + number.max(0.0);
                }
                return total;
            }
            0.0
        }
        _ => 0.0,
    }
}

fn text_of(value: Option<&Value>) -> String {
    match value {
        Some(Value::Str(text)) => text.trim().to_string(),
        Some(Value::Num(number)) => {
            if number.fract() == 0.0 {
                format!("{}", *number as i64)
            } else {
                number.to_string()
            }
        }
        _ => String::new(),
    }
}

pub fn track_from_local(raw: &Value) -> Result<Value, AppError> {
    if raw.as_obj().is_none() {
        return Err(AppError::bad_request("track must be an object"));
    }
    let id = {
        let first = text_of(raw.get("id"));
        if first.is_empty() { text_of(raw.get("videoId")) } else { first }
    };
    let title = text_of(raw.get("title"));
    if id.is_empty() || title.is_empty() {
        return Err(AppError::bad_request("track needs an id and a title"));
    }
    if id.len() > 64 || !id.bytes().all(|ch| ch.is_ascii_alphanumeric() || ch == b'_' || ch == b'-') {
        return Err(AppError::bad_request("track id is not valid"));
    }

    let mut artists: Vec<Value> = Vec::new();
    if let Some(items) = raw.get("artists").and_then(|v| v.as_arr()) {
        for item in items {
            let name = match item {
                Value::Obj(_) => text_of(item.get("name")),
                Value::Str(text) => text.trim().to_string(),
                _ => String::new(),
            };
            if !name.is_empty() {
                let artist_id = text_of(item.get("id"));
                let mut entry = obj(vec![("name", s(name))]);
                if !artist_id.is_empty() {
                    entry.set("id", s(artist_id));
                }
                artists.push(entry);
            }
        }
    }
    if artists.is_empty() {
        let artist = text_of(raw.get("artist"));
        if !artist.is_empty() {
            let split: Vec<String> = artist.split(',').map(|part| part.trim().to_string()).filter(|part| !part.is_empty()).collect();
            for name in split {
                artists.push(obj(vec![("name", s(name))]));
            }
        }
    }
    if artists.is_empty() {
        artists.push(obj(vec![("name", s("Unknown artist"))]));
    }
    let artist_line = artists.iter().filter_map(|item| item.get("name").and_then(|v| v.as_str()).map(|v| v.to_string())).collect::<Vec<_>>().join(", ");
    let mut title_candidates: Vec<String> = Vec::new();
    for value in &artists {
        if let Some(name) = value.get("name").and_then(|item| item.as_str()) {
            if !name.eq_ignore_ascii_case("Unknown artist") {
                title_candidates.push(name.to_string());
            }
        }
    }
    for part in text_of(raw.get("artist")).split(',') {
        let trimmed = part.trim();
        if !trimmed.is_empty() && !trimmed.eq_ignore_ascii_case("Unknown artist") {
            title_candidates.push(trimmed.to_string());
        }
    }
    for key in ["channel", "uploader"] {
        let value = text_of(raw.get(key));
        if !value.is_empty() && !value.eq_ignore_ascii_case("Unknown artist") {
            title_candidates.push(value);
        }
    }
    let title = clean_track_title(&title, &title_candidates);

    let mut thumb = text_of(raw.get("thumbnail"));
    if thumb.is_empty() {
        thumb = text_of(raw.get("thumbnailUrl"));
    }
    if thumb.is_empty() {
        thumb = format!("https://i.ytimg.com/vi/{}/hqdefault.jpg", id);
    }
    if thumb.len() > 1000 {
        thumb.truncate(1000);
    }

    let album = match raw.get("album") {
        Some(Value::Obj(map)) => {
            let album_id = text_of(map.get("id"));
            let album_name = {
                let name = text_of(map.get("name"));
                if name.is_empty() { text_of(map.get("title")) } else { name }
            };
            if album_name.is_empty() && album_id.is_empty() {
                Value::Null
            } else {
                let mut item = obj(vec![("name", s(album_name))]);
                if !album_id.is_empty() {
                    item.set("id", s(album_id));
                }
                item
            }
        }
        _ => Value::Null,
    };

    let mut track = obj(vec![
        ("type", s("track")),
        ("id", s(id.clone())),
        ("videoId", s(id)),
        ("title", s(title.chars().take(300).collect::<String>())),
        ("artists", arr(artists)),
        ("artist", s(artist_line)),
        ("album", album),
        ("duration", n(parse_duration(raw.get("duration")))),
        ("thumbnail", s(thumb.clone())),
        ("thumbnailUrl", s(thumb)),
        ("isExplicit", b(raw.get("isExplicit").and_then(|v| v.as_bool()).unwrap_or(false))),
    ]);
    if let Some(added_at) = raw.get("addedAt").and_then(|v| v.as_str()) {
        if !added_at.is_empty() {
            track.set("addedAt", s(added_at));
        }
    }
    Ok(track)
}

pub fn track_from_ytdlp(entry: &Value) -> Result<Value, AppError> {
    let id = text_of(entry.get("id"));
    if id.is_empty() || id == "NA" {
        return Err(AppError::bad_request("missing video id"));
    }
    let title = {
        let value = text_of(entry.get("title"));
        if value.is_empty() { "Untitled".to_string() } else { value }
    };
    let artist = {
        let mut value = text_of(entry.get("channel"));
        if value.is_empty() { value = text_of(entry.get("uploader")); }
        if value.is_empty() { value = text_of(entry.get("artist")); }
        value
    };
    let mut thumb = String::new();
    if let Some(thumbnails) = entry.get("thumbnails").and_then(|v| v.as_arr()) {
        for item in thumbnails {
            if let Some(url) = item.get("url").and_then(|v| v.as_str()) {
                thumb = url.to_string();
            }
        }
    }
    if thumb.is_empty() {
        if let Some(url) = entry.get("thumbnail").and_then(|v| v.as_str()) {
            thumb = url.to_string();
        }
    }
    let mut raw = obj(vec![
        ("id", s(id)),
        ("title", s(title)),
        ("artist", s(artist)),
        ("duration", entry.get("duration").cloned().unwrap_or(Value::Null)),
    ]);
    if !thumb.is_empty() {
        raw.set("thumbnail", s(thumb));
    }
    if let Some(channel_id) = entry.get("channel_id").and_then(|v| v.as_str()) {
        if !channel_id.is_empty() {
            let artists = arr(vec![obj(vec![("name", s(text_of(entry.get("channel")))), ("id", s(channel_id))])]);
            raw.set("artists", artists);
        }
    }
    track_from_local(&raw)
}
