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
};

export const state = {
  route: { name: 'home', id: '', query: {} },
  ready: false,
  account: null,
  accounts: [],
  library: null,
  likedIds: new Set(),
  savedAlbumIds: new Set(),
  followedArtistIds: new Set(),
  downloads: [],
  downloadIds: new Set(),
  downloadingIds: new Set(),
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
  libraryUI: { filter: 'all', sort: 'recent', query: '', seq: 0, timer: null, results: null, loading: false },
  quick: { seq: 0, timer: null, items: [], active: -1 },
  np: { open: false, tab: 'lyrics', lyrics: null, lyricsSeq: 0, lyricIndex: -1, radio: null, radioLoading: false, dragFrom: null },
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
};

let libraryChangeHandler = null;
let playerChangeHandler = null;
let downloadsChangeHandler = null;
export function onLibraryChange(handler) { libraryChangeHandler = handler; }
export function onPlayerChange(handler) { playerChangeHandler = handler; }
export function onDownloadsChange(handler) { downloadsChangeHandler = handler; }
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
  const id = state.account && state.account.id;
  return id ? { ...extra, 'X-Musify-Account': id } : { ...extra };
}

export function storedAccountId() {
  try { return localStorage.getItem('musify.account') || ''; } catch { return ''; }
}

export function rememberAccount(id) {
  try {
    if (id) localStorage.setItem('musify.account', id);
    else localStorage.removeItem('musify.account');
  } catch { /* private browsing or storage disabled */ }
}

export function refreshAccountUI() {
  const account = state.account;
  if (!account) return;
  const button = $('.profile-btn');
  if (button) button.setAttribute('aria-label', `Profile: ${account.name}. Switch profile`);
  const avatar = button && button.querySelector('.avatar');
  if (avatar) avatar.textContent = String(account.name || '?').trim().charAt(0).toUpperCase() || '?';
  if (button) button.querySelectorAll('.profile-name').forEach((node) => { node.textContent = account.name; });
}

export async function apiFetch(path, { method = 'GET', body, signal, keepalive = false } = {}) {
  const options = { method, signal, keepalive, headers: accountHeaders() };
  if (body !== undefined) {
    options.headers = accountHeaders({ 'Content-Type': 'application/json' });
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    if (error && error.name === 'AbortError') throw error;
    throw new Error('Could not reach the Musify server. Is it still running?');
  }
  let data = null;
  try { data = await response.json(); } catch { /* empty body */ }
  if (!response.ok) throw new Error((data && data.error) || `Request failed (${response.status})`);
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

export function rememberTrack(track) {
  if (track && track.id) trackCache.set(track.id, track);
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
    const pools = [library.liked, library.recent, state.downloads || [], ...(library.playlists || []).map((p) => p.tracks || [])];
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
export function isAlbumSaved(id) { return !!id && state.savedAlbumIds.has(id); }
export function isArtistFollowed(id) { return !!id && state.followedArtistIds.has(id); }

export function setLibrary(library, { notify = true } = {}) {
  state.library = library;
  state.likedIds = new Set((library.liked || []).map((track) => track.id));
  state.savedAlbumIds = new Set((library.savedAlbums || []).map((album) => album.id));
  state.followedArtistIds = new Set((library.savedArtists || []).map((artist) => artist.id));
  renderSidebar();
  refreshLikeUI();
  refreshSaveUI();
  if (notify && libraryChangeHandler) libraryChangeHandler(library);
}

// ── Offline downloads ───────────────────────────────────────────────────────
export function isDownloaded(id) { return !!id && state.downloadIds.has(id); }

export function setDownloads(list, { notify = true } = {}) {
  const clean = (list || []).filter((track) => track && track.id);
  state.downloads = clean;
  state.downloadIds = new Set(clean.map((track) => track.id));
  clean.forEach(rememberTrack);
  refreshDownloadUI();
  if (notify && downloadsChangeHandler) downloadsChangeHandler(clean);
}

export function refreshDownloadUI() {
  const countEl = $('#side-download-count');
  if (countEl) countEl.textContent = plural(state.downloads.length, 'song');
  const track = currentTrack();
  const downloaded = !!track && isDownloaded(track.id);
  for (const button of $$('.js-download-current')) {
    button.hidden = !track;
    button.disabled = !track;
    button.classList.toggle('is-active', downloaded);
    setUse(button, downloaded ? 'check' : 'download');
    button.title = downloaded ? 'Remove download' : 'Download for offline';
    button.setAttribute('aria-label', downloaded ? 'Remove download' : 'Download for offline');
  }
  for (const button of $$('[data-download-id]')) {
    const id = button.dataset.downloadId;
    const on = isDownloaded(id);
    button.classList.toggle('is-active', on);
    button.setAttribute('aria-pressed', on ? 'true' : 'false');
  }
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
  const barLike = $('#bar-like');
  if (barLike) {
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
  const playlists = [...(library.playlists || [])].sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')));
  if (!playlists.length) {
    els.sidebarPlaylists.innerHTML = '<p class="side-empty">Create your first playlist. You can add any song from its menu.</p>';
    return;
  }
  els.sidebarPlaylists.innerHTML = playlists.map((playlist) => {
    const thumb = playlist.thumbnail || (playlist.tracks && playlist.tracks[0] && playlist.tracks[0].thumbnail) || '';
    return `<a class="side-link side-playlist" href="#/local/${encodeURIComponent(playlist.id)}" data-nav="local:${esc(playlist.id)}">
      <span class="side-thumb art-wrap">${thumb ? `<img src="${esc(thumb)}" alt="" loading="lazy" onerror="this.remove()">` : icon('note')}</span>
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
  const accounts = state.accounts || [];
  const activeId = state.account && state.account.id;
  const rows = accounts.map((account) => {
    const id = esc(account.id);
    const name = esc(account.name || 'Profile');
    const active = account.id === activeId;
    const initial = String(account.name || '?').trim().charAt(0).toUpperCase() || '?';
    return `<div class="account-row${active ? ' is-active' : ''}" role="listitem">
      <button class="account-pick" type="button" data-action="switch-account" data-id="${id}" aria-pressed="${active}">
        <span class="avatar account-avatar">${esc(initial)}</span>
        <span class="account-info"><strong>${name}</strong><small>${active ? 'Listening now' : 'Switch to this profile'}</small></span>
        ${active ? `<span class="account-check">${icon('check')}</span>` : ''}
      </button>
      <button class="icon-btn" type="button" data-action="rename-account" data-id="${id}" title="Rename profile" aria-label="Rename ${name}">${icon('edit')}</button>
      <button class="icon-btn" type="button" data-action="delete-account" data-id="${id}" title="Delete profile" aria-label="Delete ${name}"${accounts.length <= 1 ? ' disabled' : ''}>${icon('trash')}</button>
    </div>`;
  }).join('');
  openModal(`<div class="modal-card account-modal">
    <div class="modal-head"><div><span class="eyebrow">Family profiles</span><h3>Who is listening?</h3></div><button class="icon-btn" data-action="close-modal" aria-label="Close">${icon('close')}</button></div>
    <div class="modal-body">
      <p class="modal-note">Each person gets their own liked songs, playlists, queue and downloads on this Musify server. Pick a profile, or add a new one for someone in your family.</p>
      <div class="account-list" role="list">${rows}</div>
      <form id="account-form" class="account-form" autocomplete="off">
        <label class="field-label" for="account-name">Add a profile</label>
        <div class="account-form-row">
          <input id="account-name" name="name" class="text-input" type="text" maxlength="40" placeholder="Name (for example, Mia)" autocomplete="off" spellcheck="false">
          <button class="pill-btn primary" type="submit">${icon('plus')}<span>Add profile</span></button>
        </div>
      </form>
      <p class="modal-note account-note">Profiles have no passwords. They keep libraries and downloads separate, but anyone who can open Musify can pick any profile. Downloaded songs are stored on the computer that runs the desktop app.</p>
    </div>
    <div class="modal-foot"><button class="pill-btn" type="button" data-action="close-modal">Close</button></div>
  </div>`);
}

export function openRenameAccountModal(account) {
  if (!account) return;
  openModal(`<div class="modal-card">
    <div class="modal-head"><div><span class="eyebrow">Family profile</span><h3>Rename profile</h3></div><button class="icon-btn" data-action="close-modal" aria-label="Close">${icon('close')}</button></div>
    <form id="account-rename-form" data-id="${esc(account.id)}" autocomplete="off">
      <div class="modal-body">
        <label class="field-label" for="account-rename-input">Profile name</label>
        <input id="account-rename-input" name="name" class="text-input" type="text" maxlength="40" value="${esc(account.name || '')}" autocomplete="off" spellcheck="false">
      </div>
      <div class="modal-foot"><button class="pill-btn" type="button" data-action="close-modal">Cancel</button><button class="pill-btn primary" type="submit">Save name</button></div>
    </form>
  </div>`);
  const input = $('#account-rename-input');
  if (input) { input.focus(); input.select(); }
}

// ── Routing helpers ─────────────────────────────────────────────────────────
const ROUTES = new Set(['home', 'search', 'library', 'liked', 'album', 'artist', 'playlist', 'local', 'browse', 'downloads']);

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
