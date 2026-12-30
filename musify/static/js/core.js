// Shared browser helpers: state, API calls, cards, caches, menus and modals.

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

export const els = {
  app: $('#app'),
  main: $('#main'),
  view: $('#view'),
  sidebarPlaylists: $('#side-playlists'),
  modalRoot: $('#modal-root'),
  menuRoot: $('#menu-root'),
  quickRoot: $('#quick-root'),
  videoModal: $('#video-modal'),
  videoFrame: $('#video-frame'),
  videoTitle: $('#video-title'),
  toastRoot: $('#toast-root'),
  npOverlay: $('#np-overlay'),
  npTabBody: $('#np-tab-body'),
  audio: $('#audio'),
  authGate: $('#auth-gate'),
};

export const state = {
  route: { name: 'home', id: '', query: {} },
  ready: false,
  offline: false,
  offlinePlayerDirty: false,
  version: '1.0.11',
  account: null,
  accounts: [],
  library: null,
  likedIds: new Set(),
  dislikedIds: new Set(),
  savedAlbumIds: new Set(),
  followedArtistIds: new Set(),
  home: null,
  moods: null,
  moodsLoading: false,
  moodsError: null,
  search: {
    query: '', filter: 'all', results: null, loading: false, seq: 0,
    timer: null, suggestTimer: null, suggestSeq: 0, suggestions: [],
  },
  detail: null,
  detailCtxKey: null,
  detailQuery: '',
  browseSeq: 0,
  libraryUI: { filter: 'all', sort: loadLibrarySort(), query: '', seq: 0, timer: null, results: null, loading: false },
  quick: { seq: 0, timer: null, items: [], active: -1 },
  np: {
    open: false, tab: 'lyrics', lyrics: null, lyricsSeq: 0, lyricIndex: -1,
    lyricsOffset: 0, lyricsFollow: true, radio: null, radioLoading: false, dragFrom: null,
  },
  jam: {
    active: false, code: '', token: '', memberId: '', role: 'guest', state: null,
    pollTimer: null, polling: false, starting: false, savedPlayer: null,
    playback: null, lastRevision: -1, error: '', endedMessage: '', restoring: false,
  },
  video: { open: false, wasPlaying: false },
  modal: { onClose: null, onConfirm: null, submitting: false, track: null },
  menu: { items: [], anchor: null },
  contextSeq: 0,
  renderToken: 0,
  player: {
    queue: [], index: -1, order: [], shuffle: false, repeat: 'off', source: null,
    position: 0, volume: 0.8, muted: false, playing: false, loading: false,
    loadedId: null, duration: 0, currentTime: 0, pendingSeek: 0, errorRetries: 0,
  },
  devices: {
    id: '', name: '', list: [], outputs: [], isOutput: false, sharedReady: false,
    sharedActive: false, sharedPlaying: false,
  },
};

export const SORT_OPTIONS = [
  ['listened', 'Last listened to'],
  ['modified', 'Last modified'],
  ['added', 'Date added'],
  ['az', 'Alphabetical (A–Z)'],
  ['za', 'Alphabetical (Z–A)'],
  ['songs', 'Most songs'],
];
const SORT_KEYS = new Set(SORT_OPTIONS.map(([key]) => key));

function loadLibrarySort() {
  try {
    const saved = localStorage.getItem('musify.library.sort');
    if (saved && SORT_KEYS.has(saved)) return saved;
  } catch { /* private browsing */ }
  return 'listened';
}

export function saveLibrarySort(value) {
  if (!SORT_KEYS.has(value)) return;
  try { localStorage.setItem('musify.library.sort', value); } catch { /* ignore */ }
}

export function sortSelectHTML(id, label, current) {
  return `<select id="${esc(id)}" class="sort-select" aria-label="${esc(label)}">${SORT_OPTIONS.map(([key, text]) => `<option value="${key}"${key === current ? ' selected' : ''}>${esc(text)}</option>`).join('')}</select>`;
}

function playlistLastPlayed(recent) {
  const played = new Map();
  for (const entry of Array.isArray(recent) ? recent : []) {
    const ctx = entry && entry.context;
    if (!ctx || !ctx.id || (ctx.type !== 'playlist' && ctx.type !== 'local')) continue;
    const at = String(entry.playedAt || '');
    if (at && at > (played.get(ctx.id) || '')) played.set(ctx.id, at);
  }
  return played;
}

export function sortPlaylists(playlists, mode = 'listened', recent = null) {
  const copy = [...(playlists || [])];
  const titleOf = (p) => String((p && (p.title || p.name)) || '');
  const stampOf = (p, keys) => {
    for (const key of keys) {
      const value = p && p[key];
      if (value) return String(value);
    }
    return '';
  };
  const alpha = (a, b) => titleOf(a).localeCompare(titleOf(b), undefined, { sensitivity: 'base' }) || String((a && a.id) || '').localeCompare(String((b && b.id) || ''));
  const countOf = (p) => Number((p && (p.trackCount ?? (p.tracks ? p.tracks.length : 0))) || 0);
  if (mode === 'az') copy.sort(alpha);
  else if (mode === 'za') copy.sort((a, b) => alpha(b, a));
  else if (mode === 'songs') copy.sort((a, b) => countOf(b) - countOf(a) || alpha(a, b));
  else if (mode === 'added') copy.sort((a, b) => stampOf(b, ['createdAt', 'updatedAt']).localeCompare(stampOf(a, ['createdAt', 'updatedAt'])) || alpha(a, b));
  else if (mode === 'modified') copy.sort((a, b) => stampOf(b, ['updatedAt', 'createdAt']).localeCompare(stampOf(a, ['updatedAt', 'createdAt'])) || alpha(a, b));
  else {
    const played = playlistLastPlayed(recent === null ? (state.library && state.library.recent) : recent);
    copy.sort((a, b) => {
      const pa = played.get(a && a.id) || '';
      const pb = played.get(b && b.id) || '';
      if (pa !== pb) return pa ? (pb ? pb.localeCompare(pa) : -1) : 1;
      return stampOf(b, ['updatedAt', 'createdAt']).localeCompare(stampOf(a, ['updatedAt', 'createdAt'])) || alpha(a, b);
    });
  }
  return copy;
}

let libraryChangeHandler = null;
let playerChangeHandler = null;
export function onLibraryChange(handler) { libraryChangeHandler = handler; }
export function onPlayerChange(handler) { playerChangeHandler = handler; }
export function notifyPlayerChange() { if (playerChangeHandler) playerChangeHandler(); }

// ── Formatting and HTML safety ──────────────────────────────────────────────
export function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}

export function icon(name, cls = 'ic') {
  return `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
}

export function setUse(button, name) {
  const use = button && button.querySelector('use');
  if (use) use.setAttribute('href', `#i-${name}`);
}

export function fmtTime(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  return hours > 0 ? `${hours}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}` : `${mins}:${String(secs).padStart(2, '0')}`;
}

export function fmtTotal(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  if (!total) return '0 min';
  const hours = Math.floor(total / 3600);
  const mins = Math.round((total % 3600) / 60);
  if (hours && mins) return `${hours} hr ${mins} min`;
  if (hours) return `${hours} hr`;
  return `${Math.max(1, mins)} min`;
}

export function fmtDate(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

export function plural(count, word) {
  return `${count} ${word}${Number(count) === 1 ? '' : 's'}`;
}

export function hashHue(text) {
  let hash = 0;
  for (const ch of String(text || 'musify')) hash = (hash * 31 + ch.codePointAt(0)) % 360;
  return hash;
}

export function heroColor(text, saturation = 36, lightness = 24) {
  return `hsl(${hashHue(text)} ${saturation}% ${lightness}%)`;
}

export function setHero(value) {
  els.main.style.setProperty('--hero-color', value);
}

export function typeLabel(type) {
  return { track: 'Song', album: 'Album', artist: 'Artist', playlist: 'Playlist', liked: 'Playlist' }[type] || 'Music';
}

export function subtitleFor(item) {
  switch (item.type) {
    case 'track': return item.artist || 'Unknown artist';
    case 'album': return [item.artist, item.year].filter(Boolean).join(' · ') || 'Album';
    case 'artist': return 'Artist';
    case 'playlist': return item.author || 'Playlist';
    case 'liked': return 'Playlist';
    default: return '';
  }
}

export function hrefFor(item) {
  if (!item) return null;
  const id = encodeURIComponent(item.id || '');
  switch (item.type) {
    case 'liked': return '#/liked';
    case 'album': return `#/album/${id}`;
    case 'artist': return `#/artist/${id}`;
    case 'playlist': return item.local ? `#/local/${id}` : `#/playlist/${id}`;
    case 'track': {
      if (item.album && item.album.id) return `#/album/${encodeURIComponent(item.album.id)}`;
      const artist = (item.artists || []).find((a) => a && a.id);
      return artist ? `#/artist/${encodeURIComponent(artist.id)}` : null;
    }
    default: return null;
  }
}

// ── API ─────────────────────────────────────────────────────────────────────
export function accountHeaders(extra = {}) {
  // Browser requests use the server session cookie. No account id is stored
  // locally, so the same account can be signed in on several devices.
  return { ...extra };
}

export function accountAvatarHTML(account, extraClass = '') {
  const name = (account && account.name) || '?';
  const initial = String(name).trim().charAt(0).toUpperCase() || '?';
  const avatar = account && account.avatar;
  const cls = extraClass ? `avatar ${extraClass}` : 'avatar';
  if (avatar) return `<span class="${cls}"><img src="${esc(avatar)}" alt=""></span>`;
  return `<span class="${cls}">${esc(initial)}</span>`;
}

export function refreshAccountUI() {
  const account = state.account;
  if (!account) return;
  const button = $('.profile-btn');
  if (button) button.setAttribute('aria-label', `Account: ${account.name}. Open account`);
  const avatar = button && button.querySelector('.avatar');
  if (avatar) {
    avatar.innerHTML = account.avatar
      ? `<img src="${esc(account.avatar)}" alt="">`
      : esc(String(account.name || '?').trim().charAt(0).toUpperCase() || '?');
  }
  if (button) button.querySelectorAll('.profile-name').forEach((node) => { node.textContent = account.name; });
}

// One random id per open page. The server uses it to skip sending a page its
// own library change back, so a device does not refetch work it just did.
const pageClientId = `c-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
export function clientId() { return pageClientId; }

export function jamApiFetch(path, { method = 'GET', body, signal, keepalive = false } = {}) {
  const extra = { 'X-Musify-Client': pageClientId };
  if (state.jam && state.jam.token) extra['X-Jam-Token'] = state.jam.token;
  const options = { method, signal, keepalive, headers: accountHeaders(extra) };
  if (body !== undefined) {
    options.headers = accountHeaders({ ...extra, 'Content-Type': 'application/json' });
    options.body = JSON.stringify(body);
  }
  return sendFetch(path, options);
}

export async function apiFetch(path, { method = 'GET', body, signal, keepalive = false } = {}) {
  const extra = { 'X-Musify-Client': pageClientId };
  const options = { method, signal, keepalive, headers: accountHeaders(extra) };
  if (body !== undefined) {
    options.headers = accountHeaders({ ...extra, 'Content-Type': 'application/json' });
    options.body = JSON.stringify(body);
  }
  return sendFetch(path, options);
}

async function sendFetch(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    if (error && error.name === 'AbortError') throw error;
    throw new Error('Could not reach the Musify server. Is it still running?');
  }
  let data = null;
  try { data = await response.json(); } catch { /* empty body */ }
  if (!response.ok) {
    if (response.status === 401 && !String(path).startsWith('/api/auth/') && !String(path).startsWith('/api/jams')) {
      window.dispatchEvent(new CustomEvent('musify:auth-required'));
    }
    throw new Error((data && data.error) || `Request failed (${response.status})`);
  }
  return data;
}

// ── Toasts ──────────────────────────────────────────────────────────────────
export function toast(message, kind = '', iconName = null, duration = 2600) {
  const el = document.createElement('div');
  el.className = `toast${kind === 'error' ? ' error' : ''}`;
  el.innerHTML = `${icon(iconName || (kind === 'error' ? 'close' : 'check'))}<span></span>`;
  el.querySelector('span').textContent = message;
  els.toastRoot.appendChild(el);
  while (els.toastRoot.children.length > 3) els.toastRoot.firstElementChild.remove();
  setTimeout(() => {
    el.classList.add('leaving');
    setTimeout(() => el.remove(), 230);
  }, duration);
}

// ── Caches and playback contexts ────────────────────────────────────────────
export const trackCache = new Map();
export const entityCache = new Map();
export const detailCache = new Map();
export const contexts = new Map();

const TITLE_NOISE = /(official|audio|video|lyric|visuali[sz]er|m\/v|\bmv\b|\bhd\b|\bhq\b|4k|remaster|explicit|color coded|clean version)/i;

function normalizeArtistName(raw) {
  let name = String(raw || '').trim();
  for (let i = 0; i < 4; i += 1) {
    const lower = name.toLowerCase();
    if (lower.endsWith(' - topic') && name.length > 8) name = name.slice(0, -8).trim();
    else if (lower.endsWith('vevo') && name.length > 4) name = name.slice(0, -4).trim();
    else if (lower.endsWith(' official') && name.length > 9) name = name.slice(0, -9).trim();
    else break;
  }
  return name;
}

function escapeRegExp(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

export function cleanTitle(rawTitle, artist) {
  const original = String(rawTitle || '').trim();
  if (!original) return original;
  let title = original;
  title = title.replace(/\s*[\(\[\{【]([^\)\]\}】]*)[\)\]\}】]/g, (match, inner) => (TITLE_NOISE.test(inner) ? '' : match));
  title = title.replace(/\s*[-–—:|]\s*(official\s+)?(music\s+video|lyric\s+video|video|audio|lyrics|visuali[sz]er|m\/v|mv|official)\s*$/i, '');
  const candidates = [];
  if (Array.isArray(artist)) {
    for (const item of artist) {
      if (item && typeof item === 'object' && item.name) candidates.push(item.name);
      else if (typeof item === 'string') candidates.push(item);
    }
  }
  if (typeof artist === 'string' && artist) {
    for (const part of artist.split(',')) candidates.push(part);
  }
  for (const rawName of candidates) {
    const names = new Set([normalizeArtistName(rawName), String(rawName || '').trim()]);
    for (const candidate of names) {
      if (!candidate || /^unknown artist$/i.test(candidate)) continue;
      const escaped = escapeRegExp(candidate);
      title = title.replace(new RegExp(`\\s*[\\(\\[\\{]\\s*${escaped}\\s*[\\)\\]\\}]`, 'gi'), '');
      const prefix = new RegExp(`^\\s*${escaped}\\s*[-–—:|•/]\\s*`, 'i');
      const suffix = new RegExp(`\\s*[-–—:|•/]\\s*${escaped}\\s*$`, 'i');
      if (prefix.test(title)) { title = title.replace(prefix, ''); break; }
      if (suffix.test(title)) { title = title.replace(suffix, ''); break; }
    }
  }
  title = title.replace(/\s+/g, ' ').replace(/^[\s\-–—:|•/]+|[\s\-–—:|•/]+$/g, '').trim();
  return title || original;
}

export function rememberTrack(track) {
  if (track && track.id) {
    if (typeof track.title === 'string') {
      const artists = [];
      if (Array.isArray(track.artists)) {
        for (const item of track.artists) artists.push(item && typeof item === 'object' ? item.name : item);
      }
      if (track.artist) artists.push(track.artist);
      track.title = cleanTitle(track.title, artists);
    }
    trackCache.set(track.id, track);
  }
  return track;
}

export function rememberItem(item) {
  if (!item || !item.id) return item;
  if (item.type === 'track') rememberTrack(item);
  else if (item.type) entityCache.set(`${item.type}|${item.id}`, item);
  return item;
}

export function ensureEntity(type, id) {
  return entityCache.get(`${type}|${id}`) || null;
}

export function registerContext(tracks, source) {
  const key = `ctx${++state.contextSeq}`;
  const clean = (tracks || []).filter((track) => track && track.id).map(rememberTrack);
  contexts.set(key, { tracks: clean, source: source || { type: 'collection', id: '', title: 'Queue' } });
  return key;
}

export function trackForId(id) {
  if (!id) return null;
  if (trackCache.has(id)) return trackCache.get(id);
  const inQueue = state.player.queue.find((track) => track && track.id === id);
  if (inQueue) return rememberTrack(inQueue);
  const library = state.library;
  if (library) {
    const pools = [library.liked, library.disliked, library.recent, ...(library.playlists || []).map((p) => p.tracks || [])];
    for (const pool of pools) {
      const found = (pool || []).find((track) => track && track.id === id);
      if (found) return rememberTrack(found);
    }
  }
  if (state.detail && state.detail.tracks) {
    const found = state.detail.tracks.find((track) => track && track.id === id);
    if (found) return rememberTrack(found);
  }
  return null;
}

export function findLocalPlaylist(id) {
  return (state.library && state.library.playlists || []).find((playlist) => playlist.id === id) || null;
}

export function currentTrack() {
  const player = state.player;
  return player.index >= 0 && player.index < player.queue.length ? player.queue[player.index] : null;
}

// ── Library indexes and shared button states ────────────────────────────────
export function isLiked(id) { return !!id && state.likedIds.has(id); }
export function isDisliked(id) { return !!id && state.dislikedIds.has(id); }
export function isDislikedPlaylistSource(source) { return !!source && source.id === 'disliked-songs'; }
export function isAlbumSaved(id) { return !!id && state.savedAlbumIds.has(id); }
export function isArtistFollowed(id) { return !!id && state.followedArtistIds.has(id); }

export function setLibrary(library, { notify = true } = {}) {
  state.library = library;
  state.likedIds = new Set((library.liked || []).map((track) => track.id));
  state.dislikedIds = new Set((library.disliked || []).map((track) => track.id));
  state.savedAlbumIds = new Set((library.savedAlbums || []).map((album) => album.id));
  state.followedArtistIds = new Set((library.savedArtists || []).map((artist) => artist.id));
  renderSidebar();
  refreshLikeUI();
  refreshSaveUI();
  if (notify && libraryChangeHandler) libraryChangeHandler(library);
}

// ── Device-first library sync ───────────────────────────────────────────────
// The device updates its own library first, then sends the change. Each change
// carries a device time. The server keeps the newest change for each item, and
// old or repeated changes are ignored. Pending changes stay on the device and
// retry until the server accepts them.
let clientClock = 0;
export function nextClientTime() {
  clientClock = Math.max(Date.now(), clientClock + 1);
  return clientClock;
}

function nowIso() { return new Date().toISOString(); }

function refreshLocalPlaylist(playlist) {
  const tracks = Array.isArray(playlist.tracks) ? playlist.tracks : [];
  const first = tracks[0];
  const thumb = (first && (first.thumbnail || first.thumbnailUrl)) || '';
  playlist.trackCount = tracks.length;
  playlist.thumbnail = thumb;
  playlist.thumbnailUrl = thumb;
  playlist.updatedAt = nowIso();
}

function syncLocalDislikedPlaylist(library) {
  const disliked = Array.isArray(library.disliked) ? library.disliked.slice() : [];
  const first = disliked[0];
  const stamp = (first && first.addedAt) || '';
  const thumb = (first && (first.thumbnail || first.thumbnailUrl)) || '';
  if (!Array.isArray(library.playlists)) library.playlists = [];
  const existing = library.playlists.find((item) => item && item.id === 'disliked-songs');
  if (!existing) {
    library.playlists.unshift({
      type: 'playlist', id: 'disliked-songs', title: 'Disliked Songs', name: 'Disliked Songs',
      description: 'Songs you disliked. Musify skips them in queues and radio.', author: 'You',
      thumbnail: thumb, thumbnailUrl: thumb, trackCount: disliked.length, tracks: disliked,
      createdAt: stamp || nowIso(), updatedAt: stamp || nowIso(), local: true, special: 'disliked',
    });
    return;
  }
  existing.type = 'playlist';
  existing.title = 'Disliked Songs';
  existing.name = 'Disliked Songs';
  existing.description = 'Songs you disliked. Musify skips them in queues and radio.';
  existing.author = 'You';
  existing.local = true;
  existing.special = 'disliked';
  existing.tracks = disliked;
  existing.trackCount = disliked.length;
  existing.thumbnail = thumb;
  existing.thumbnailUrl = thumb;
  if (stamp) existing.updatedAt = stamp;
}

export function applyLibraryChange(library, change) {
  const lib = JSON.parse(JSON.stringify(library || {}));
  for (const key of ['liked', 'disliked', 'playlists', 'savedAlbums', 'savedArtists', 'recent', 'recentSearches']) {
    if (!Array.isArray(lib[key])) lib[key] = [];
  }
  if (!change || !change.kind) return lib;
  if (change.kind === 'like' || change.kind === 'dislike') {
    const bucket = change.kind === 'like' ? 'liked' : 'disliked';
    const other = change.kind === 'like' ? 'disliked' : 'liked';
    const track = change.track;
    if (!track || !track.id) return lib;
    const active = !!change.active;
    lib[bucket] = lib[bucket].filter((item) => item && item.id !== track.id);
    if (active) {
      lib[bucket].unshift({ ...track, addedAt: nowIso() });
      lib[other] = lib[other].filter((item) => item && item.id !== track.id);
    }
    if (change.kind === 'dislike' || active) syncLocalDislikedPlaylist(lib);
    return lib;
  }
  if (change.kind === 'album' || change.kind === 'artist') {
    const bucket = change.kind === 'album' ? 'savedAlbums' : 'savedArtists';
    const item = change.kind === 'album' ? change.album : change.artist;
    if (!item || !item.id) return lib;
    const active = !!change.active;
    lib[bucket] = lib[bucket].filter((entry) => entry && entry.id !== item.id);
    if (active) {
      const thumb = item.thumbnail || item.thumbnailUrl || '';
      const title = item.title || item.name || (change.kind === 'album' ? 'Album' : 'Artist');
      const entry = change.kind === 'album'
        ? {
          type: 'album', id: item.id, title, artist: item.artist || '',
          artists: Array.isArray(item.artists) ? item.artists : [], thumbnail: thumb, thumbnailUrl: thumb,
          year: item.year || '', trackCount: Number(item.trackCount) || 0,
        }
        : { type: 'artist', id: item.id, title, name: title, thumbnail: thumb, thumbnailUrl: thumb };
      lib[bucket].unshift(entry);
    }
    return lib;
  }
  if (change.kind === 'playlist-create') {
    const source = change.playlist || {};
    if (!source.id || lib.playlists.some((entry) => entry && entry.id === source.id)) return lib;
    const stamp = nowIso();
    const track = change.track && change.track.id ? { ...change.track, addedAt: stamp } : null;
    const tracks = track ? [track] : [];
    const thumb = track ? (track.thumbnail || track.thumbnailUrl || '') : '';
    const name = source.title || source.name || 'Playlist';
    lib.playlists.unshift({
      type: 'playlist', id: source.id, title: name, name,
      description: String(source.description || '').trim().slice(0, 300), author: 'You',
      thumbnail: thumb, thumbnailUrl: thumb, trackCount: tracks.length, tracks,
      createdAt: stamp, updatedAt: stamp, local: true,
    });
    return lib;
  }
  if (change.kind === 'playlist-update') {
    const playlist = lib.playlists.find((entry) => entry && entry.id === change.playlistId);
    if (!playlist) return lib;
    if (typeof change.name === 'string' && change.name.trim()) {
      const name = change.name.trim().slice(0, 120);
      playlist.title = name;
      playlist.name = name;
    }
    if (typeof change.description === 'string') playlist.description = change.description.trim().slice(0, 300);
    playlist.updatedAt = nowIso();
    return lib;
  }
  if (change.kind === 'playlist-delete') {
    lib.playlists = lib.playlists.filter((entry) => entry && entry.id !== change.playlistId);
    return lib;
  }
  if (change.kind === 'playlist-add-track') {
    const playlist = lib.playlists.find((entry) => entry && entry.id === change.playlistId);
    const track = change.track;
    if (!playlist || !track || !track.id) return lib;
    const tracks = Array.isArray(playlist.tracks) ? playlist.tracks.slice() : [];
    const at = Number.isInteger(change.position) ? Math.max(0, Math.min(tracks.length, change.position)) : tracks.length;
    tracks.splice(at, 0, { ...track, addedAt: nowIso() });
    playlist.tracks = tracks;
    refreshLocalPlaylist(playlist);
    return lib;
  }
  if (change.kind === 'playlist-remove-track') {
    const playlist = lib.playlists.find((entry) => entry && entry.id === change.playlistId);
    if (!playlist || !Array.isArray(playlist.tracks)) return lib;
    let tracks = playlist.tracks.slice();
    let at = Number.isInteger(change.index) ? change.index : -1;
    const id = change.videoId || (change.track && change.track.id) || '';
    if (at < 0 || at >= tracks.length || (id && tracks[at] && tracks[at].id !== id)) {
      at = tracks.findIndex((track) => track && track.id === id);
    }
    if (at >= 0) tracks.splice(at, 1);
    playlist.tracks = tracks;
    refreshLocalPlaylist(playlist);
    return lib;
  }
  if (change.kind === 'playlist-reorder') {
    const playlist = lib.playlists.find((entry) => entry && entry.id === change.playlistId);
    if (!playlist || !Array.isArray(playlist.tracks)) return lib;
    const tracks = playlist.tracks.slice();
    if (change.from < 0 || change.to < 0 || change.from >= tracks.length || change.to >= tracks.length) return lib;
    const [moved] = tracks.splice(change.from, 1);
    tracks.splice(change.to, 0, moved);
    playlist.tracks = tracks;
    refreshLocalPlaylist(playlist);
    return lib;
  }
  return lib;
}

function libraryOpRequest(change, time) {
  const playlistId = change.playlistId || (change.playlist && change.playlist.id) || '';
  if (change.kind === 'like') return { path: '/api/library/like', method: 'POST', body: { track: change.track, liked: !!change.active, client_time: time } };
  if (change.kind === 'dislike') return { path: '/api/library/dislike', method: 'POST', body: { track: change.track, disliked: !!change.active, client_time: time } };
  if (change.kind === 'album') return { path: '/api/library/albums', method: 'POST', body: { album: change.album, saved: !!change.active, client_time: time } };
  if (change.kind === 'artist') return { path: '/api/library/artists', method: 'POST', body: { artist: change.artist, saved: !!change.active, client_time: time } };
  if (change.kind === 'playlist-create') {
    const body = {
      id: playlistId, name: change.playlist.title || change.playlist.name || 'Playlist',
      description: change.playlist.description || '', client_time: time,
    };
    if (change.track && change.track.id) body.track = change.track;
    return { path: '/api/library/playlists', method: 'POST', body };
  }
  if (change.kind === 'playlist-update') return { path: `/api/library/playlists/${encodeURIComponent(playlistId)}`, method: 'PUT', body: { name: change.name, description: change.description, client_time: time } };
  if (change.kind === 'playlist-delete') return { path: `/api/library/playlists/${encodeURIComponent(playlistId)}`, method: 'DELETE', body: { client_time: time } };
  if (change.kind === 'playlist-add-track') return { path: `/api/library/playlists/${encodeURIComponent(playlistId)}/tracks`, method: 'POST', body: { track: change.track, position: change.position, client_time: time } };
  if (change.kind === 'playlist-remove-track') return { path: `/api/library/playlists/${encodeURIComponent(playlistId)}/remove`, method: 'POST', body: { video_id: change.videoId || (change.track && change.track.id) || '', index: change.index, client_time: time } };
  if (change.kind === 'playlist-reorder') return { path: `/api/library/playlists/${encodeURIComponent(playlistId)}/reorder`, method: 'POST', body: { from: change.from, to: change.to, client_time: time } };
  return null;
}

function pendingOpsKey() {
  return state.account && state.account.id ? `musify.pending.${state.account.id}` : '';
}

function loadPendingOps() {
  const key = pendingOpsKey();
  if (!key) return [];
  try {
    const raw = JSON.parse(localStorage.getItem(key) || '[]');
    return Array.isArray(raw) ? raw.filter((op) => op && op.change && Number.isFinite(op.time)) : [];
  } catch { return []; }
}

function savePendingOps(ops) {
  const key = pendingOpsKey();
  if (!key) return;
  try {
    if (ops.length) localStorage.setItem(key, JSON.stringify(ops));
    else localStorage.removeItem(key);
  } catch { /* private browsing */ }
}

let libraryFlushing = false;
let libraryFlushTimer = null;
function scheduleLibraryFlush(delay = 0) {
  if (libraryFlushTimer) return;
  libraryFlushTimer = setTimeout(() => {
    libraryFlushTimer = null;
    flushLibraryOps();
  }, delay);
}

async function flushLibraryOps() {
  if (libraryFlushing || !state.account || !state.ready) return;
  libraryFlushing = true;
  let lastLibrary = null;
  try {
    while (true) {
      const ops = loadPendingOps();
      if (!ops.length) break;
      const op = ops[0];
      const request = libraryOpRequest(op.change, op.time);
      if (!request) {
        ops.shift();
        savePendingOps(ops);
        continue;
      }
      try {
        const data = await apiFetch(request.path, { method: request.method, body: request.body });
        const current = loadPendingOps();
        const at = current.findIndex((item) => item.time === op.time);
        if (at >= 0) current.splice(at, 1);
        savePendingOps(current);
        if (data && data.library) lastLibrary = data.library;
        if (!current.length && lastLibrary) {
          setLibrary(lastLibrary);
          lastLibrary = null;
        }
      } catch (error) {
        const message = (error && error.message) || '';
        if ((typeof navigator !== 'undefined' && navigator.onLine === false) || /Could not reach/.test(message)) {
          scheduleLibraryFlush(3000);
          break;
        }
        // The server refused this change. Drop it and use the server state.
        const current = loadPendingOps();
        const at = current.findIndex((item) => item.time === op.time);
        if (at >= 0) {
          current.splice(at, 1);
          savePendingOps(current);
        }
        lastLibrary = null;
        try {
          const fresh = await apiFetch('/api/library');
          if (!loadPendingOps().length) setLibrary(fresh);
        } catch { scheduleLibraryFlush(3000); break; }
        toast(message || 'A library change could not be saved.', 'error');
      }
    }
  } finally {
    libraryFlushing = false;
  }
}

export function enqueueLibraryChange(change) {
  if (!state.library || !change) return;
  const time = nextClientTime();
  const ops = loadPendingOps();
  ops.push({ change, time });
  savePendingOps(ops);
  setLibrary(applyLibraryChange(state.library, change));
  scheduleLibraryFlush();
}

// Apply saved device changes after the server library loads, then send them.
export function resumeLibraryOps() {
  if (!state.library) return;
  const ops = loadPendingOps();
  if (!ops.length) return;
  let lib = state.library;
  for (const op of ops) lib = applyLibraryChange(lib, op.change);
  setLibrary(lib);
  scheduleLibraryFlush();
}

// ── Live library sync from other devices ────────────────────────────────────
// Each signed-in page keeps a server-sent-event connection open. When another
// device changes the library, the server sends an event at once, this page
// loads the new library, and the open page updates without a reload.
let libraryEvents = null;
let librarySyncBusy = false;
let librarySyncAgain = false;
let librarySyncReturnTimer = null;

async function refreshLibraryFromServer() {
  if (!state.account || !state.ready || state.offline) return;
  // Do not read the library in the middle of sending this device's own queued
  // changes, or a change could be applied twice.
  if (libraryFlushing) {
    clearTimeout(librarySyncReturnTimer);
    librarySyncReturnTimer = setTimeout(() => { refreshLibraryFromServer(); }, 120);
    return;
  }
  if (librarySyncBusy) { librarySyncAgain = true; return; }
  librarySyncBusy = true;
  try {
    const fresh = await apiFetch('/api/library');
    if (!state.account || !state.ready || state.offline) return;
    let lib = fresh;
    for (const op of loadPendingOps()) lib = applyLibraryChange(lib, op.change);
    if (JSON.stringify(lib) === JSON.stringify(state.library)) return;
    setLibrary(lib);
  } catch { /* The next event or reconnect tries again. */ }
  finally {
    librarySyncBusy = false;
    if (librarySyncAgain) { librarySyncAgain = false; refreshLibraryFromServer(); }
  }
}

export function syncLibraryNow() { refreshLibraryFromServer(); }

export function stopLibrarySync() {
  clearTimeout(librarySyncReturnTimer);
  librarySyncReturnTimer = null;
  if (libraryEvents) {
    try { libraryEvents.close(); } catch { /* ignore */ }
    libraryEvents = null;
  }
}

export function startLibrarySync() {
  stopLibrarySync();
  if (typeof EventSource === 'undefined' || !state.account) return;
  const accountId = state.account.id;
  const source = new EventSource(`/api/library/events?client=${encodeURIComponent(pageClientId)}`);
  libraryEvents = source;
  source.addEventListener('library', () => { refreshLibraryFromServer(); });
  source.onerror = () => {
    // EventSource reconnects by itself. Stop it if the account changed.
    if (!state.account || state.account.id !== accountId) stopLibrarySync();
  };
}

export function refreshLikeUI() {
  for (const button of $$('.like-btn[data-id]')) {
    const on = isLiked(button.dataset.id);
    button.classList.toggle('is-liked', on);
    setUse(button, on ? 'heart-fill' : 'heart');
    button.setAttribute('aria-pressed', on ? 'true' : 'false');
  }
  const track = currentTrack();
  const on = !!track && isLiked(track.id);
  for (const barLike of $$('.js-bar-like')) {
    barLike.hidden = !track;
    barLike.disabled = !track;
    barLike.classList.toggle('is-liked', on);
    setUse(barLike, on ? 'heart-fill' : 'heart');
    barLike.setAttribute('aria-pressed', on ? 'true' : 'false');
    barLike.title = on ? 'Remove from Liked Songs' : 'Save to Liked Songs';
  }
  const overlayLike = $('.js-like-current');
  if (overlayLike) {
    overlayLike.classList.toggle('is-liked', on);
    setUse(overlayLike, on ? 'heart-fill' : 'heart');
    const label = overlayLike.querySelector('span');
    if (label) label.textContent = on ? 'Liked' : 'Like';
    const text = on ? 'Remove from Liked Songs' : 'Save to Liked Songs';
    overlayLike.setAttribute('aria-label', text);
    overlayLike.title = text;
  }
  refreshDislikeUI();
}

export function refreshDislikeUI() {
  for (const button of $$('.dislike-btn[data-id]')) {
    const on = isDisliked(button.dataset.id);
    button.classList.toggle('is-disliked', on);
    setUse(button, on ? 'thumb-down-fill' : 'thumb-down');
    button.setAttribute('aria-pressed', on ? 'true' : 'false');
    const text = on ? 'Remove from Disliked Songs' : 'Dislike song';
    button.setAttribute('aria-label', text);
    button.title = text;
  }
  const track = currentTrack();
  const on = !!track && isDisliked(track.id);
  for (const barDislike of $$('.js-bar-dislike')) {
    barDislike.hidden = !track;
    barDislike.disabled = !track;
    barDislike.classList.toggle('is-disliked', on);
    setUse(barDislike, on ? 'thumb-down-fill' : 'thumb-down');
    barDislike.setAttribute('aria-pressed', on ? 'true' : 'false');
    barDislike.title = on ? 'Remove from Disliked Songs' : 'Dislike song';
  }
  const overlayDislike = $('.js-dislike-current');
  if (overlayDislike) {
    overlayDislike.classList.toggle('is-disliked', on);
    setUse(overlayDislike, on ? 'thumb-down-fill' : 'thumb-down');
    const label = overlayDislike.querySelector('span');
    if (label) label.textContent = on ? 'Disliked' : 'Dislike';
    const text = on ? 'Remove from Disliked Songs' : 'Dislike song';
    overlayDislike.setAttribute('aria-label', text);
    overlayDislike.title = text;
  }
}

export function refreshSaveUI() {
  for (const button of $$('.js-save-album')) {
    const saved = isAlbumSaved(button.dataset.id);
    button.classList.toggle('active', saved);
    setUse(button, saved ? 'check' : 'plus');
    button.title = saved ? 'Remove saved album' : 'Save album';
    button.setAttribute('aria-pressed', saved ? 'true' : 'false');
  }
  for (const button of $$('.js-follow-artist')) {
    const following = isArtistFollowed(button.dataset.id);
    button.classList.toggle('active', following);
    setUse(button, following ? 'check' : 'plus');
    const label = button.querySelector('span');
    if (label) label.textContent = following ? 'Following' : 'Follow';
    button.setAttribute('aria-pressed', following ? 'true' : 'false');
  }
}

export function renderSidebar() {
  const library = state.library;
  if (!library) return;
  const liked = library.liked || [];
  const countEl = $('#side-liked-count');
  if (countEl) countEl.textContent = plural(liked.length, 'song');
  if (!els.sidebarPlaylists) return;
  const sortMode = state.libraryUI.sort;
  const sortBox = $('#side-sort');
  if (sortBox) {
    const select = sortBox.querySelector('select');
    if (!select) sortBox.innerHTML = sortSelectHTML('side-playlist-sort', 'Sort playlists', sortMode);
    else if (select.value !== sortMode) select.value = sortMode;
  }
  const playlists = sortPlaylists(library.playlists, sortMode, library.recent);
  if (!playlists.length) {
    els.sidebarPlaylists.innerHTML = '<p class="side-empty">Create your first playlist. You can add any song from its menu.</p>';
    return;
  }
  els.sidebarPlaylists.innerHTML = playlists.map((playlist) => {
    const thumb = playlist.thumbnail || (playlist.tracks && playlist.tracks[0] && playlist.tracks[0].thumbnail) || '';
    const special = playlist.id === 'disliked-songs';
    const thumbHTML = special
      ? `<span class="side-thumb art-wrap disliked">${icon('thumb-down-fill')}</span>`
      : `<span class="side-thumb art-wrap">${thumb ? `<img src="${esc(thumb)}" alt="" loading="lazy" onerror="this.remove()">` : icon('note')}</span>`;
    return `<a class="side-link side-playlist" href="#/local/${encodeURIComponent(playlist.id)}" data-nav="local:${esc(playlist.id)}">
      ${thumbHTML}
      <span class="side-link-text"><strong>${esc(playlist.title || playlist.name)}</strong><small>Playlist · You</small></span>
    </a>`;
  }).join('');
}

// ── Artwork ─────────────────────────────────────────────────────────────────
export function artContents(item, fallbackIcon = 'note') {
  const url = item && (item.thumbnail || item.thumbnailUrl);
  const fallback = `<span class="art-fallback">${icon(fallbackIcon)}</span>`;
  return url ? `${fallback}<img src="${esc(url)}" alt="" loading="lazy" onerror="this.remove()">` : fallback;
}

export function skeletonCardsHTML(count = 8) {
  return Array.from({ length: count }, () => '<div class="skeleton-card"><div class="skeleton sk-art"></div><div class="skeleton sk-line"></div><div class="skeleton sk-line short"></div></div>').join('');
}

export function skeletonRowsHTML(count = 6) {
  return Array.from({ length: count }, () => '<div class="skeleton-row"><div class="skeleton sk-art"></div><div class="sk-lines"><div class="skeleton sk-line"></div><div class="skeleton sk-line short"></div></div></div>').join('');
}

export function detailSkeletonHTML() {
  return `<div class="page detail-page"><div class="skeleton-detail"><div style="display:flex;gap:24px;align-items:flex-end;flex-wrap:wrap"><div class="skeleton" style="width:clamp(140px,17vw,220px);aspect-ratio:1;border-radius:8px"></div><div style="flex:1;min-width:200px"><div class="skeleton" style="height:14px;width:90px;margin-bottom:14px"></div><div class="skeleton" style="height:54px;width:70%;margin-bottom:14px"></div><div class="skeleton" style="height:14px;width:45%"></div></div></div><div style="margin-top:36px">${skeletonRowsHTML(8)}</div></div></div>`;
}

export function emptyStateHTML({ iconName = 'note', title, text, actions = '' }) {
  return `<div class="empty-state"><div class="empty-icon">${icon(iconName)}</div><h3>${esc(title)}</h3><p>${esc(text)}</p>${actions}</div>`;
}

export function noticeHTML(text, kind = '') {
  return `<div class="notice ${kind === 'error' ? 'error' : ''}">${icon('radio')}<span>${esc(text)}</span></div>`;
}

// ── Menus ───────────────────────────────────────────────────────────────────
export function openMenu(anchor, items) {
  state.menu.items = items;
  state.menu.anchor = anchor;
  els.menuRoot.innerHTML = items.map((item, index) => {
    if (item.sep) return '<div class="menu-sep"></div>';
    return `<button class="menu-item${item.danger ? ' danger' : ''}" role="menuitem" data-menu-index="${index}"${item.disabled ? ' disabled' : ''}>${icon(item.icon || 'note')}<span>${esc(item.label)}</span></button>`;
  }).join('');
  els.menuRoot.classList.remove('hidden');
  const rect = typeof anchor.getBoundingClientRect === 'function'
    ? anchor.getBoundingClientRect()
    : { left: anchor.left || 0, right: anchor.right ?? anchor.left ?? 0, top: anchor.top || 0, bottom: anchor.bottom ?? anchor.top ?? 0, width: anchor.width || 0 };
  const menuW = els.menuRoot.offsetWidth || 230;
  const menuH = els.menuRoot.offsetHeight || 280;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  let left = rect.width > 0 ? rect.right - menuW : rect.left;
  left = Math.max(8, Math.min(left, vw - menuW - 8));
  let top = rect.bottom + 6;
  if (top + menuH > vh - 8) top = rect.top - menuH - 6;
  top = Math.max(8, Math.min(top, vh - menuH - 8));
  els.menuRoot.style.left = `${left}px`;
  els.menuRoot.style.top = `${top}px`;
}

export function closeMenu() {
  if (!els.menuRoot.classList.contains('hidden')) {
    els.menuRoot.classList.add('hidden');
    els.menuRoot.innerHTML = '';
  }
  state.menu.items = [];
  state.menu.anchor = null;
}

export async function activateMenuItem(index) {
  const item = state.menu.items[index];
  closeMenu();
  if (item && typeof item.onClick === 'function') {
    try { await item.onClick(); } catch (error) { toast(error.message || 'Something went wrong.', 'error'); }
  }
}

// ── Modals ──────────────────────────────────────────────────────────────────
export function openModal(html, { onClose = null } = {}) {
  els.modalRoot.innerHTML = `<div class="modal-backdrop" data-action="close-modal"></div>${html}`;
  els.modalRoot.classList.remove('hidden');
  state.modal.onClose = onClose;
}

export function closeModal() {
  if (els.modalRoot.classList.contains('hidden')) return;
  els.modalRoot.classList.add('hidden');
  els.modalRoot.innerHTML = '';
  const callback = state.modal.onClose;
  state.modal = { onClose: null, onConfirm: null, submitting: false, track: null };
  if (typeof callback === 'function') callback();
}

export function openConfirm({ title, message, confirmLabel = 'Confirm', danger = false, onConfirm }) {
  state.modal.onConfirm = onConfirm;
  openModal(`<div class="modal-card confirm-dialog">
    <div class="modal-head"><div><span class="eyebrow">Please confirm</span><h3>${esc(title)}</h3></div><button class="icon-btn" data-action="close-modal" aria-label="Close">${icon('close')}</button></div>
    <div class="modal-body"><p class="modal-note">${esc(message)}</p></div>
    <div class="modal-foot"><button class="pill-btn" type="button" data-action="close-modal">Cancel</button><button class="pill-btn ${danger ? 'danger' : 'primary'}" type="button" data-action="confirm-modal">${esc(confirmLabel)}</button></div>
  </div>`, { onClose: () => { state.modal.onConfirm = null; } });
}

export function openProfileModal() {
  const account = state.account;
  if (!account) return;
  const id = esc(account.id);
  const name = esc(account.name || 'Account');
  const hasPassword = !!account.hasPassword;
  const currentField = hasPassword
    ? `<label class="field-label" for="account-current-password">Current password</label>
      <input id="account-current-password" name="currentPassword" class="text-input" type="password" autocomplete="current-password" required>`
    : `<p class="modal-note account-note">This account has no password yet. Set one so only people who know it can sign in.</p>`;
  openModal(`<div class="modal-card account-modal">
    <div class="modal-head"><div><span class="eyebrow">Server account</span><h3>${name}</h3></div><button class="icon-btn" data-action="close-modal" aria-label="Close">${icon('close')}</button></div>
    <div class="modal-body">
      <div class="account-self">
        ${accountAvatarHTML(account, 'account-avatar')}
        <div class="account-info"><strong>${name}</strong><small>Signed in · ${hasPassword ? 'password set' : 'no password yet'}</small></div>
        <span class="account-check">${icon('check')}</span>
      </div>
      <div class="avatar-edit-row">
        <input id="account-avatar-input" type="file" accept="image/png,image/jpeg,image/webp" hidden>
        <button class="pill-btn" type="button" data-action="pick-avatar">${icon('edit')}<span>${account.avatar ? 'Change photo' : 'Add photo'}</span></button>
        ${account.avatar ? `<button class="pill-btn" type="button" data-action="remove-avatar">${icon('trash')}<span>Remove photo</span></button>` : ''}
      </div>
      <p class="modal-note">Your account and library are stored on this Musify server. Sign in with the same name and password on your phone or another browser. Both devices stay signed in at the same time.</p>
      <form id="account-password-form" class="account-form" autocomplete="off">
        <span class="field-label">${hasPassword ? 'Change password' : 'Set a password'}</span>
        ${currentField}
        <label class="field-label" for="account-new-password">New password</label>
        <input id="account-new-password" name="newPassword" class="text-input" type="password" minlength="4" autocomplete="new-password" placeholder="At least 4 characters" required>
        <button class="pill-btn primary" type="submit">${icon('check')}<span>${hasPassword ? 'Change password' : 'Set password'}</span></button>
      </form>
      <div class="account-manage-actions">
        <button class="pill-btn" type="button" data-action="rename-account" data-id="${id}">${icon('edit')}<span>Rename</span></button>
        <button class="pill-btn" type="button" data-action="sign-out">${icon('user')}<span>Sign out</span></button>
        <button class="pill-btn danger" type="button" data-action="delete-account" data-id="${id}">${icon('trash')}<span>Delete account</span></button>
      </div>
      <p class="account-version">Musify v${esc(state.version || '')}</p>
    </div>
    <div class="modal-foot"><button class="pill-btn" type="button" data-action="close-modal">Close</button></div>
  </div>`);
}

export function showAuthGate(mode = 'login', { error = '', notice = '', name = '' } = {}) {
  const gate = els.authGate || $('#auth-gate');
  if (!gate) return;
  const signup = mode === 'register';
  gate.innerHTML = `<div class="auth-card">
    <div class="auth-brand"><span class="brand-mark" aria-hidden="true"><svg viewBox="0 0 32 32"><circle cx="16" cy="16" r="15" fill="currentColor"/><path d="M8 12.5c5.5-1.7 11-1.2 16 1.2M9 17c4.6-1.3 9.1-.9 13.4 1.1M10.5 21.2c3.4-.9 6.8-.6 10 .9" fill="none" stroke="#000" stroke-width="2.6" stroke-linecap="round"/></svg></span><span>Musify</span></div>
    <h1 id="auth-title">${signup ? 'Create your account' : 'Sign in to Musify'}</h1>
    <p class="auth-lead">${signup ? 'Create an account on this server. Use the same name and password on your phone and other browsers.' : 'Your account lives on the Musify server. Sign in here and on your phone at the same time.'}</p>
    <div class="auth-tabs" role="tablist" aria-label="Account access">
      <button class="auth-tab${signup ? '' : ' active'}" type="button" role="tab" aria-selected="${signup ? 'false' : 'true'}" data-action="auth-tab" data-mode="login">Sign in</button>
      <button class="auth-tab${signup ? ' active' : ''}" type="button" role="tab" aria-selected="${signup ? 'true' : 'false'}" data-action="auth-tab" data-mode="register">Create account</button>
    </div>
    <form id="auth-form" class="auth-form" data-mode="${signup ? 'register' : 'login'}" autocomplete="on">
      ${error ? `<p class="auth-error" role="alert">${esc(error)}</p>` : ''}
      ${notice ? `<p class="auth-notice">${esc(notice)}</p>` : ''}
      <label class="field-label" for="auth-name">Account name</label>
      <input id="auth-name" name="name" class="text-input" type="text" maxlength="40" value="${esc(name)}" autocomplete="username" placeholder="For example, Jacob" spellcheck="false" required>
      <label class="field-label" for="auth-password">Password</label>
      <input id="auth-password" name="password" class="text-input" type="password" autocomplete="${signup ? 'new-password' : 'current-password'}" placeholder="${signup ? 'At least 4 characters' : 'Password'}"${signup ? ' minlength="4" required' : ''}>
      ${signup ? '' : '<p class="auth-hint">Older accounts with no password yet can leave this blank, or type a new password to lock the account.</p>'}
      <button class="pill-btn primary auth-submit" type="submit">${signup ? 'Create account' : 'Sign in'}</button>
    </form>
    <p class="auth-foot">Both your browser and phone can be signed in to the same account at the same time.</p>
  </div>`;
  gate.classList.remove('hidden');
  gate.removeAttribute('aria-hidden');
  document.body.classList.add('auth-open');
  const input = $('#auth-name');
  if (input) setTimeout(() => { try { input.focus(); } catch { /* ignore */ } }, 30);
}

export function hideAuthGate() {
  const gate = els.authGate || $('#auth-gate');
  if (!gate) return;
  gate.classList.add('hidden');
  gate.setAttribute('aria-hidden', 'true');
  gate.innerHTML = '';
  document.body.classList.remove('auth-open');
}

export function openRenameAccountModal(account) {
  if (!account) return;
  openModal(`<div class="modal-card">
    <div class="modal-head"><div><span class="eyebrow">Server account</span><h3>Rename account</h3></div><button class="icon-btn" data-action="close-modal" aria-label="Close">${icon('close')}</button></div>
    <form id="account-rename-form" data-id="${esc(account.id)}" autocomplete="off">
      <div class="modal-body">
        <label class="field-label" for="account-rename-input">Account name</label>
        <input id="account-rename-input" name="name" class="text-input" type="text" maxlength="40" value="${esc(account.name || '')}" autocomplete="off" spellcheck="false">
      </div>
      <div class="modal-foot"><button class="pill-btn" type="button" data-action="close-modal">Cancel</button><button class="pill-btn primary" type="submit">Save name</button></div>
    </form>
  </div>`);
  const input = $('#account-rename-input');
  if (input) { input.focus(); input.select(); }
}

// ── Routing helpers ─────────────────────────────────────────────────────────
const ROUTES = new Set(['home', 'search', 'library', 'liked', 'album', 'artist', 'playlist', 'local', 'browse', 'jam', 'downloads']);

export function parseRoute() {
  const raw = location.hash.replace(/^#\/?/, '') || 'home';
  const [pathPart, queryPart = ''] = raw.split('?');
  const segments = pathPart.split('/').filter(Boolean).map((part) => { try { return decodeURIComponent(part); } catch { return part; } });
  let name = segments[0] || 'home';
  let id = segments[1] || '';
  if (!ROUTES.has(name)) { name = 'home'; id = ''; }
  const query = {};
  for (const [key, value] of new URLSearchParams(queryPart)) query[key] = value;
  return { name, id, query };
}

export function navigate(to) {
  let target = String(to || '/home');
  if (!target.startsWith('#')) target = `#${target.startsWith('/') ? '' : '/'}${target}`;
  if (location.hash === target) window.dispatchEvent(new HashChangeEvent('hashchange'));
  else location.hash = target;
}

export async function saveRecentSearch(query) {
  const clean = String(query || '').trim();
  if (!clean) return;
  try {
    const data = await apiFetch('/api/search/recent', { method: 'POST', body: { query: clean } });
    if (state.library) state.library.recentSearches = data.recentSearches || [];
  } catch { /* A failed recent-search write must not block searching. */ }
}
