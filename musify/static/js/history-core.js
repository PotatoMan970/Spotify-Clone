// Rules for continuing playback from listening history when the queue ends.
// Pure helpers: no DOM, no network. Used by player.js and unit tests.

export const HISTORY_WINDOW = 20;
export const HISTORY_SEED_LIMIT = 4;
export const HISTORY_BATCH_SIZE = 20;

function recentWindow(recent) {
  return (Array.isArray(recent) ? recent : [])
    .filter((track) => track && track.id)
    .slice(0, HISTORY_WINDOW);
}

// Pick seeds spread across the last 15-20 listened songs. Avoid seeds used by
// an earlier continuation until every song in the window has been a seed.
export function pickHistorySeeds(recent = [], used = new Set(), limit = HISTORY_SEED_LIMIT) {
  const window = recentWindow(recent);
  if (!window.length || limit <= 0) return [];
  const fresh = window.filter((track) => !used.has(track.id));
  const pool = fresh.length ? fresh : window;
  const count = Math.min(limit, pool.length);
  const out = [];
  const seen = new Set();
  for (let i = 0; i < count; i += 1) {
    const index = count === 1 ? 0 : Math.round((i * (pool.length - 1)) / (count - 1));
    const track = pool[index];
    if (track && !seen.has(track.id)) {
      seen.add(track.id);
      out.push(track);
    }
  }
  for (const track of pool) {
    if (out.length >= count) break;
    if (!seen.has(track.id)) {
      seen.add(track.id);
      out.push(track);
    }
  }
  return out;
}

// Mix song lists from several seeds in turns, so every seed adds songs and no
// song appears twice. Excluded ids (current queue, already generated) are skipped.
export function mixRadioResults(lists = [], { exclude = new Set(), limit = HISTORY_BATCH_SIZE } = {}) {
  const clean = (Array.isArray(lists) ? lists : [])
    .map((list) => (Array.isArray(list) ? list : []).filter((track) => track && track.id));
  const out = [];
  const seen = new Set(exclude);
  const maxLen = clean.reduce((max, list) => Math.max(max, list.length), 0);
  for (let i = 0; i < maxLen && out.length < limit; i += 1) {
    for (const list of clean) {
      const track = list[i];
      if (!track || !track.id || seen.has(track.id)) continue;
      seen.add(track.id);
      out.push(track);
      if (out.length >= limit) break;
    }
  }
  return out;
}

export function shuffleTracks(list, rng = Math.random) {
  const out = (Array.isArray(list) ? list : []).slice();
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rng() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

// Build the continuation queue. Radio results come first. If they are few or
// missing, fill with the user's own last 20 songs (shuffled, not in the queue).
export function buildHistoryQueue({
  recent = [],
  radioLists = [],
  exclude = new Set(),
  limit = HISTORY_BATCH_SIZE,
  rng = Math.random,
} = {}) {
  const history = recentWindow(recent);
  const out = mixRadioResults(radioLists, { exclude: new Set(exclude), limit });
  const target = out.length ? Math.min(limit, 8) : limit;
  if (out.length < target) {
    const seen = new Set([...exclude, ...out.map((track) => track.id)]);
    const fill = shuffleTracks(history.filter((track) => !seen.has(track.id)), rng);
    out.push(...fill.slice(0, target - out.length));
  }
  return out.slice(0, limit);
}
