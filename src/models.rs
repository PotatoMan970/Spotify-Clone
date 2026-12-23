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
