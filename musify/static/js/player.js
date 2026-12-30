// Playback engine: audio element, queue rules, persistence, now-playing,
// lyrics, radio and the music-video switch. Mirrors musify/player.py.

import {
  $, $$, els, state, icon, setUse, esc, fmtTime, plural, currentTrack, rememberTrack, refreshLikeUI, isDisliked, isDislikedPlaylistSource, nextClientTime,
  accountHeaders, apiFetch, jamApiFetch, toast, navigate, typeLabel, artContents, openModal, cleanTitle,
} from './core.js';
import {
  prefetchPercentFor, isPrefetching, isPermanentlyDownloaded, getPlaybackBlob, memoryBlobFor,
  schedulePrefetch, cacheTrackManually, onOfflineChange, saveOfflineSnapshot,
} from './offline.js';
import { HISTORY_WINDOW, pickHistorySeeds, buildHistoryQueue } from './history-core.js';

const audio = els.audio;
const p = state.player;
// Songs the user explicitly chose (a selected row, Play now, Play next or Add to
// queue) can play even when they are in Disliked Songs. Automatic queues still
// skip disliked tracks.
const explicitDislikedIds = new Set();
function canPlayQueuedTrack(track) {
  return !!track && (!isDisliked(track.id) || isDislikedPlaylistSource(p.source) || explicitDislikedIds.has(track.id));
}
let persistTimer = null;
let jamPlayAttemptAt = 0;
let jamLocalActionAt = 0;
let jamLastHardSeekAt = 0;
const LYRIC_OFFSET_PREFIX = 'musify.lyrics.offset.';
const DEVICE_POLL_MS = 1000;
let deviceIdentity = null;
let lastLocalChangeAt = 0;
let lastQueueSig = '';
let lastQueueSentAt = 0;
let pushRemoteTimer = null;
let sharedAccountId = '';
let lastDeviceModalSig = '';
let pendingLocalTrackId = '';
let localSelectionAt = 0;

// ── Offline audio cache ─────────────────────────────────────────────────────
// Temporary prefetch and permanent downloads live in offline.js. This file
// only chooses the playback source and asks for the next 30 queue songs.
let activeAudioBlobUrl = '';
let audioSourceSeq = 0;
let prefetchRefreshTimer = null;

// ── History continuation ────────────────────────────────────────────────────
// When the queue ends, build a new queue from the last 20 songs the user
// played. Radio from a few of those songs adds new picks; the recent songs
// themselves fill gaps. Prebuild two songs before the end so playback is smooth.
let historyNext = null;
let historyLoading = false;
let historyPlayNow = false;
let historyEpoch = 0;
let historyQueueRef = null;
const historyUsedSeeds = new Set();
const historyGeneratedIds = new Set();

function resetHistoryContinuation() {
  historyEpoch += 1;
  historyNext = null;
  historyLoading = false;
  historyPlayNow = false;
  historyQueueRef = null;
  historyUsedSeeds.clear();
  historyGeneratedIds.clear();
}

function updateQueueCacheUI(onlyId = '') {
  for (const box of $$('.queue-cache[data-track-id]')) {
    const id = box.dataset.trackId || '';
    if (onlyId && id !== onlyId) continue;
    const downloaded = isPermanentlyDownloaded(id);
    const percent = prefetchPercentFor(id);
    const saving = isPrefetching(id);
    const label = box.querySelector('.cache-pct');
    if (label) label.textContent = downloaded ? 'Downloaded' : `${percent}% cached`;
    const button = box.querySelector('.cache-btn');
    if (button) {
      const done = downloaded || percent >= 100;
      button.disabled = done || saving;
      button.textContent = downloaded ? 'Downloaded' : percent >= 100 ? 'Saved' : saving ? 'Saving…' : 'Cache';
      button.title = downloaded ? 'Permanently downloaded' : percent >= 100 ? 'Saved in temporary cache' : saving ? 'Saving on this device' : 'Save this song in the temporary cache';
      button.setAttribute('aria-label', downloaded ? 'Permanently downloaded' : percent >= 100 ? 'Saved in temporary cache' : saving ? 'Saving on this device' : 'Cache this song on this device');
    }
  }
}

// Upcoming songs in real play order. Shuffle and repeat are already part of
// p.order. With repeat all, one full loop is the maximum useful look-ahead.
function upcomingQueueTracks(limit = 300) {
  const result = [];
  if (!p.queue.length || p.index < 0) return result;
  const len = p.order.length;
  const currentPos = p.order.indexOf(p.index);
  if (currentPos < 0 || !len) return result;
  const max = p.repeat === 'all' ? Math.min(limit, Math.max(0, len - 1)) : Math.min(limit, Math.max(0, len - 1 - currentPos));
  for (let step = 1; step <= max; step += 1) {
    let pos = currentPos + step;
    if (pos >= len) {
      if (p.repeat !== 'all') break;
      pos %= len;
    }
    const index = p.order[pos];
    if (index === p.index) continue;
    const track = p.queue[index];
    if (!track || !track.id) continue;
    if (!result.some((item) => item.id === track.id)) result.push(track);
  }
  return result;
}

function revokeActiveBlobUrl() {
  if (activeAudioBlobUrl) {
    try { URL.revokeObjectURL(activeAudioBlobUrl); } catch { /* ignore */ }
    activeAudioBlobUrl = '';
  }
}

function startBlobAudioFrom(blob) {
  revokeActiveBlobUrl();
  if (!(blob instanceof Blob) || blob.size <= 0) return '';
  activeAudioBlobUrl = URL.createObjectURL(blob);
  return activeAudioBlobUrl;
}

// Playback priority: permanent download, then temporary cache, then stream.
async function applyAudioSource(track, seq, networkSrc, autoplay) {
  let blob = null;
  try {
    const result = await getPlaybackBlob(track.id);
    blob = result.blob || null;
  } catch { blob = null; }
  if (seq !== audioSourceSeq || p.loadedId !== track.id) return;
  if (!blob) blob = memoryBlobFor(track.id);
  const src = blob ? startBlobAudioFrom(blob) : networkSrc;
  if (!src) return;
  audio.src = src;
  audio.load();
  if (autoplay) attemptPlay();
}

export async function cacheTrackById(trackId) {
  if (!trackId) return;
  const track = p.queue.find((item) => item && item.id === trackId) || { id: trackId, title: 'This song' };
  await cacheTrackManually(track);
}

function prefetchUpcoming() {
  const current = currentTrack();
  schedulePrefetch({ current, upcoming: upcomingQueueTracks() }).catch(() => { /* best effort */ });
}

function detectDeviceName() {
  const ua = navigator.userAgent || '';
  if (/iPhone/.test(ua)) return 'iPhone';
  if (/iPad/.test(ua)) return 'iPad';
  if (/Android/.test(ua)) return /Mobile/.test(ua) ? 'Android phone' : 'Android tablet';
  const browser = /Edg\//.test(ua) ? 'Edge' : /Chrome\//.test(ua) ? 'Chrome' : /Firefox\//.test(ua) ? 'Firefox' : /Safari\//.test(ua) ? 'Safari' : 'Browser';
  const os = /Windows/.test(ua) ? 'Windows' : /Mac OS X|Macintosh/.test(ua) ? 'Mac' : /Linux/.test(ua) ? 'Linux' : '';
  return os ? `${browser} on ${os}` : browser;
}

function getDeviceIdentity() {
  if (deviceIdentity) return deviceIdentity;
  let id = '';
  let name = '';
  try {
    // Keep the id per tab so another open tab is a separate device and cannot
    // overwrite the song this tab is playing.
    id = sessionStorage.getItem('musify.device.id') || '';
    name = localStorage.getItem('musify.device.name') || '';
  } catch { /* private browsing */ }
  if (!id) {
    id = `dev-${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36)}`;
    try { sessionStorage.setItem('musify.device.id', id); } catch { /* ignore */ }
  }
  if (!name) {
    name = detectDeviceName();
    try { localStorage.setItem('musify.device.name', name); } catch { /* ignore */ }
  }
  deviceIdentity = { id, name };
  return deviceIdentity;
}

function sharedDeviceMode() {
  return state.ready && !!state.account && !state.jam.active;
}

function isRemoteListener() {
  return sharedDeviceMode() && state.devices.list.length > 0 && !state.devices.isOutput;
}

function mirroringShared() {
  return isRemoteListener() && state.devices.sharedActive;
}

function transportPlaying() {
  if (mirroringShared()) return state.devices.sharedPlaying;
  return p.playing;
}

function markLocalChange(force = false) {
  if (!sharedDeviceMode()) return;
  lastLocalChangeAt = Date.now();
  if (state.devices.isOutput || force) {
    clearTimeout(pushRemoteTimer);
    pushRemoteTimer = window.setTimeout(() => { pushRemoteState(); }, 40);
  }
}

function isFreshLocalSelection() {
  if (!pendingLocalTrackId) return false;
  if (Date.now() - localSelectionAt > 10000) {
    pendingLocalTrackId = '';
    return false;
  }
  const cur = currentTrack();
  return !!cur && cur.id === pendingLocalTrackId;
}

// A song the user picked on this device is the source of truth for shared
// playback. Send it right away instead of waiting for a shared state poll.
function markLocalSelection(track) {
  if (!sharedDeviceMode()) return;
  localSelectionAt = Date.now();
  pendingLocalTrackId = track && track.id ? track.id : '';
  state.devices.sharedReady = true;
  markLocalChange(true);
}

// Make iOS treat this as music: plays with the silent switch and in the background.
audio.setAttribute('playsinline', '');
audio.setAttribute('webkit-playsinline', '');
try {
  if ('audioSession' in navigator) navigator.audioSession.type = 'playback';
} catch { /* Newer iOS only. */ }

// ── Queue order helpers ─────────────────────────────────────────────────────
function buildOrder() {
  const n = p.queue.length;
  if (!n) { p.order = []; return; }
  if (!p.shuffle || p.index < 0) { p.order = Array.from({ length: n }, (_, i) => i); return; }
  const rest = Array.from({ length: n }, (_, i) => i).filter((i) => i !== p.index);
  for (let i = rest.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [rest[i], rest[j]] = [rest[j], rest[i]];
  }
  p.order = [p.index, ...rest];
}

function nextIndexFor(auto = false) {
  if (!p.queue.length || p.index < 0) return [null, false];
  const curTrack = p.queue[p.index];
  if (auto && p.repeat === 'one' && canPlayQueuedTrack(curTrack)) return [p.index, true];
  const pos = p.order.indexOf(p.index);
  if (pos >= 0) {
    for (let i = pos + 1; i < p.order.length; i += 1) {
      const index = p.order[i];
      const track = p.queue[index];
      if (canPlayQueuedTrack(track)) return [index, false];
    }
    if (p.repeat === 'all') {
      for (let i = 0; i <= pos && i < p.order.length; i += 1) {
        const index = p.order[i];
        const track = p.queue[index];
        if (canPlayQueuedTrack(track)) return [index, false];
      }
    }
  }
  return [null, false];
}

export function restorePlayer(saved) {
  // Always stop the previous audio first (profile switch and first boot).
  clearTimeout(persistTimer);
  persistTimer = null;
  audioSourceSeq += 1;
  try { audio.pause(); } catch { /* not loaded yet */ }
  audio.removeAttribute('src');
  audio.load();
  revokeActiveBlobUrl();
  els.app.classList.remove('is-playing');
  audio.playbackRate = 1;
  state.np.lyrics = null;
  state.np.lyricIndex = -1;
  state.np.radio = null;
  state.np.radioLoading = false;
  resetHistoryContinuation();
  explicitDislikedIds.clear();
  if (!saved || typeof saved !== 'object') {
    p.queue = []; p.index = -1; p.order = []; p.shuffle = false; p.repeat = 'off';
    p.source = null; p.currentTime = 0; p.position = 0; p.duration = 0;
    p.loadedId = null; p.playing = false; p.loading = false; p.pendingSeek = 0; p.errorRetries = 0;
    updatePlayerUI();
    updateCurrentRows();
    prefetchUpcoming();
    return;
  }
  const tracks = (Array.isArray(saved.tracks) ? saved.tracks : []).filter((t) => t && t.id).slice(0, 500).map(rememberTrack);
  const n = tracks.length;
  let index = Number.isInteger(saved.index) ? saved.index : -1;
  if (index < 0 || index >= n) index = n ? 0 : -1;
  let order = (Array.isArray(saved.order) ? saved.order : []).filter((i, pos, arr) => Number.isInteger(i) && i >= 0 && i < n && arr.indexOf(i) === pos);
  if (!order.length) order = tracks.map((_, i) => i);
  for (let i = 0; i < n; i += 1) if (!order.includes(i)) order.push(i);
  if (index >= 0 && !order.includes(index)) order.unshift(index);
  p.queue = tracks;
  p.index = index;
  p.order = n ? order : [];
  p.shuffle = !!saved.shuffle;
  p.repeat = ['off', 'all', 'one'].includes(saved.repeat) ? saved.repeat : 'off';
  p.source = saved.source && typeof saved.source === 'object' ? saved.source : null;
  // A saved queue keeps only the disliked songs the user chose by hand.
  if (!isDislikedPlaylistSource(p.source)) {
    for (const track of tracks) if (track && isDisliked(track.id)) explicitDislikedIds.add(track.id);
  }
  const volume = typeof saved.volume === 'number' ? saved.volume : 0.8;
  p.volume = Math.max(0, Math.min(1, volume));
  p.muted = false;
  p.currentTime = Math.max(0, Number(saved.position) || 0);
  p.position = p.currentTime;
  p.duration = currentTrack()?.duration || 0;
  p.loadedId = null;
  p.playing = false;
  p.loading = false;
  p.pendingSeek = 0;
  p.errorRetries = 0;
  p.lyrics = null;
  audio.volume = p.volume;
  audio.muted = false;
  updatePlayerUI();
  updateCurrentRows();
  prefetchUpcoming();
}

// ── Persistence ─────────────────────────────────────────────────────────────
function snapshot() {
  const cur = currentTrack();
  const position = cur ? (p.loadedId === cur.id ? (audio.currentTime || p.currentTime || 0) : (p.currentTime || 0)) : 0;
  return {
    tracks: p.queue, index: p.index, order: p.order, shuffle: p.shuffle, repeat: p.repeat,
    source: p.source, position, volume: p.volume, client_time: nextClientTime(),
  };
}

export async function persistStateNow(keepalive = false) {
  if (!state.ready || state.jam.active || mirroringShared()) return;
  clearTimeout(persistTimer);
  persistTimer = null;
  const snap = snapshot();
  // Keep a local snapshot so the queue and position survive an offline restart.
  if (state.account) {
    saveOfflineSnapshot({ account: state.account, library: state.library, player: snap, home: state.home }).catch(() => {});
  }
  if (state.offline) {
    state.offlinePlayerDirty = true;
    return;
  }
  try {
    const response = await fetch('/api/state', {
      method: 'PUT', headers: accountHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify(snap), keepalive,
    });
    if (response && response.ok) state.offlinePlayerDirty = false;
    else state.offlinePlayerDirty = true;
  } catch { state.offlinePlayerDirty = true; /* Persistence is best-effort and must never interrupt playback. */ }
}

export function persistStateSoon() {
  if (!state.ready || state.jam.active || mirroringShared()) return;
  clearTimeout(persistTimer);
  persistTimer = setTimeout(() => persistStateNow(), 700);
}

// ── Audio loading and events ────────────────────────────────────────────────
function attemptPlay(silent = false) {
  const result = audio.play();
  if (!result || typeof result.catch !== 'function') return;
  result.catch((error) => {
    if (error && error.name === 'AbortError') return;
    p.playing = false;
    p.loading = false;
    updatePlayerUI();
    if (silent) return;
    if (error && error.name === 'NotAllowedError') toast('Tap play to start listening.', '', 'play');
    else toast('Playback could not start. Tap play to try again.', 'error');
  });
}

function startAudio(index, startAt = 0, isRetry = false, autoplay = true, localIntent = true) {
  if (index < 0 || index >= p.queue.length) return;
  const requested = p.queue[index];
  if (requested && !canPlayQueuedTrack(requested)) {
    p.index = index;
    const [target] = nextIndexFor(false);
    if (target != null) { startAudio(target, 0, false, autoplay, localIntent); return; }
    p.loadedId = null; p.playing = false; p.loading = false; p.currentTime = 0; p.duration = 0;
    audio.pause(); updatePlayerUI(); updateCurrentRows(); persistStateSoon();
    return;
  }
  p.index = index;
  const track = rememberTrack(p.queue[index]);
  if (!p.order.includes(index)) p.order.push(index);
  p.errorRetries = isRetry ? p.errorRetries : 0;
  p.loadedId = track.id;
  p.duration = Number(track.duration) || 0;
  p.currentTime = Math.max(0, Number(startAt) || 0);
  p.pendingSeek = p.currentTime;
  p.playing = false;
  p.loading = autoplay;
  p.source = p.source || { type: 'track', id: track.id, title: track.title };
  if (p.source.type !== 'radio') state.np.radio = null;
  p.lyrics = null;
  state.np.lyrics = null;
  state.np.lyricIndex = -1;
  state.np.lyricsOffset = 0;
  audio.pause();
  audio.playbackRate = 1;
  const params = new URLSearchParams();
  const accountId = state.account && state.account.id;
  if (accountId) params.set('account', accountId);
  if (isRetry) params.set('retry', String(p.errorRetries));
  const suffix = params.toString();
  const networkSrc = `/api/stream/${encodeURIComponent(track.id)}${suffix ? `?${suffix}` : ''}`;
  audioSourceSeq += 1;
  const sourceSeq = audioSourceSeq;
  // Pick local permanent download, then temporary cache, then the stream.
  applyAudioSource(track, sourceSeq, networkSrc, autoplay);
  prefetchUpcoming();
  maybePrefetchHistoryContinuation();
  updatePlayerUI();
  updateCurrentRows();
  if (autoplay && !isRetry && !(state.jam.active && state.jam.role !== 'owner')) recordRecent(track);
  if (state.np.open) {
    if (state.np.tab === 'lyrics') loadLyrics(track.id);
    else renderNpTab();
  }
  if (localIntent) markLocalSelection(track);
  else markLocalChange();
  persistStateSoon();
}

export function loadTrack(index, autoplay = true, { startAt = 0, localIntent = true } = {}) {
  startAudio(index, startAt, false, autoplay, localIntent);
}

async function recordRecent(track) {
  try {
    const data = await apiFetch('/api/library/recent', { method: 'POST', body: { track, context: p.source } });
    if (state.library) state.library.recent = data.recent || state.library.recent;
  } catch { /* Recent history is not critical to playback. */ }
}

audio.addEventListener('play', () => {
  p.playing = true;
  p.loading = false;
  els.app.classList.add('is-playing');
  updatePlayerUI();
  updateMediaSession();
  markLocalChange();
  prefetchUpcoming();
});

audio.addEventListener('pause', () => {
  p.playing = false;
  p.loading = false;
  els.app.classList.remove('is-playing');
  updatePlayerUI();
  updateMediaSession();
  markLocalChange();
  persistStateSoon();
});

audio.addEventListener('loadedmetadata', () => {
  const cur = currentTrack();
  if (!cur || p.loadedId !== cur.id) return;
  if (Number.isFinite(audio.duration) && audio.duration > 0) p.duration = audio.duration;
  if (p.pendingSeek > 0) {
    try { audio.currentTime = Math.min(p.pendingSeek, Math.max(0, p.duration - 0.25)); } catch { /* ignore */ }
  }
  p.pendingSeek = 0;
  p.loading = false;
  updateProgressUI();
  updateMediaSession();
});

audio.addEventListener('durationchange', () => {
  const cur = currentTrack();
  if (cur && p.loadedId === cur.id && Number.isFinite(audio.duration) && audio.duration > 0) {
    p.duration = audio.duration;
    updateProgressUI();
  }
});

audio.addEventListener('timeupdate', () => {
  if (state.seeking) return;
  // Keep the requested position while a new seek waits for file metadata.
  if (p.loadedId && Number.isFinite(audio.currentTime) && !(p.pendingSeek > 0 && audio.currentTime === 0)) {
    p.currentTime = audio.currentTime;
  }
  updateProgressUI();
  highlightLyrics();
});

audio.addEventListener('ended', () => {
  if (state.jam.active) {
    if (state.jam.role === 'owner') jamOwnerAction('next');
    return;
  }
  const [target, replay] = nextIndexFor(true);
  if (replay) {
    if (p.loadedId !== currentTrack()?.id) loadTrack(p.index, true, { startAt: 0 });
    else { audio.currentTime = 0; attemptPlay(); }
    return;
  }
  if (target == null) {
    if (continueAtQueueEnd(true)) return;
    p.playing = false;
    p.currentTime = p.duration || 0;
    updatePlayerUI();
    updateMediaSession();
    persistStateNow();
    return;
  }
  loadTrack(target, true);
});

audio.addEventListener('error', async () => {
  const cur = currentTrack();
  if (!cur || p.loadedId !== cur.id || !audio.getAttribute('src')) return;
  if (state.video.open) return;
  // If the network failed, try the copy saved on this device before giving up.
  if (!String(audio.src || '').startsWith('blob:')) {
    let blob = null;
    try { blob = (await getPlaybackBlob(cur.id)).blob; } catch { blob = null; }
    if (blob && p.loadedId === cur.id && currentTrack() && currentTrack().id === cur.id && audio.getAttribute('src')) {
      const blobSrc = startBlobAudioFrom(blob);
      if (blobSrc) {
        audio.src = blobSrc;
        audio.load();
        attemptPlay();
        return;
      }
    }
  }
  if (p.errorRetries < 1) {
    p.errorRetries += 1;
    const position = p.currentTime || 0;
    startAudio(p.index, position, true, true);
    return;
  }
  p.loading = false;
  p.playing = false;
  updatePlayerUI();
  toast(`Could not play "${cur.title}". Try the next song.`, 'error');
});

// ── Jam synchronization ─────────────────────────────────────────────────────
function jamSource(jam) {
  return { type: 'jam', id: jam.code, title: `Jam ${jam.code}` };
}

export function capturePlayerSnapshot() {
  try { return JSON.parse(JSON.stringify(snapshot())); } catch { return null; }
}

export function expectedJamPosition() {
  const playback = state.jam.playback;
  if (!playback) return 0;
  let pos = Number(playback.position) || 0;
  if (playback.playing) pos += Math.max(0, Date.now() - playback.at) / 1000;
  const duration = Number(playback.duration) || 0;
  if (duration > 0) pos = Math.min(pos, duration);
  return Math.max(0, pos);
}

async function jamOwnerAction(action, body = null) {
  if (!state.jam.active) return null;
  try {
    const data = await jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}/${action}`, {
      method: 'POST', body: body === null ? {} : body,
    });
    if (data && data.jam) applyJamPlayback(data.jam);
    return data;
  } catch (error) {
    toast(error.message || 'The jam action failed.', 'error');
    return null;
  }
}

export function applyJamPlayback(jam) {
  if (!jam) return;
  state.jam.state = jam;
  if (jam.you && jam.you.role) state.jam.role = jam.you.role;
  if (typeof jam.revision === 'number') state.jam.lastRevision = jam.revision;
  const now = Date.now();
  state.jam.playback = {
    position: Number(jam.position) || 0,
    duration: Number(jam.duration) || 0,
    at: now,
    playing: !!jam.playing,
  };
  const tracks = (Array.isArray(jam.queue) ? jam.queue : [])
    .filter((track) => track && track.id)
    .map((track) => rememberTrack({ ...track }));
  const source = jamSource(jam);
  if (!tracks.length || !(jam.index >= 0 && jam.index < tracks.length)) {
    const hadSomething = p.queue.length || p.loadedId || p.playing;
    p.queue = []; p.index = -1; p.order = []; p.shuffle = false; p.repeat = 'off';
    p.source = source; p.currentTime = 0; p.position = 0; p.duration = 0;
    p.loadedId = null; p.playing = false; p.loading = false; p.pendingSeek = 0; p.errorRetries = 0;
    state.np.lyrics = null; state.np.lyricIndex = -1; state.np.radio = null;
    if (hadSomething) {
      try { audio.pause(); } catch { /* not loaded yet */ }
      audio.removeAttribute('src');
      audio.load();
      els.app.classList.remove('is-playing');
    }
    updatePlayerUI();
    updateCurrentRows();
    if (state.np.open) renderNpTab();
    window.dispatchEvent(new CustomEvent('musify:jam-change'));
    return;
  }
  const target = jam.index;
  const targetTrack = tracks[target];
  const sameQueue = p.queue.length === tracks.length && p.queue.every((track, i) => track.id === tracks[i].id);
  if (!sameQueue) {
    p.queue = tracks;
    p.order = tracks.map((_, i) => i);
    p.index = target;
  } else {
    p.index = target;
    if (p.order.length !== tracks.length) p.order = tracks.map((_, i) => i);
  }
  p.shuffle = false;
  p.repeat = 'off';
  p.source = source;
  state.np.radio = null;
  const expected = expectedJamPosition();
  const owner = state.jam.role === 'owner';
  if (p.loadedId !== targetTrack.id) {
    startAudio(target, expected, false, !!jam.playing);
  } else {
    const curTrack = currentTrack();
    if (curTrack && curTrack.id === targetTrack.id) {
      if (Number.isFinite(audio.duration) && audio.duration > 0) p.duration = audio.duration;
      const duration = p.duration || Number(targetTrack.duration) || 0;
      const clamped = duration > 0 ? Math.min(expected, Math.max(0, duration - 0.05)) : expected;
      if (owner) {
        // The owner's device is the clock. Never seek it to the server time.
        audio.playbackRate = 1;
        if (now - jamLocalActionAt > 1500) {
          if (jam.playing) {
            if (audio.readyState < 1) {
              p.pendingSeek = clamped;
              p.currentTime = clamped;
            }
            if (audio.paused && !audio.ended && now - jamPlayAttemptAt > 2000) {
              jamPlayAttemptAt = now;
              attemptPlay(true);
            }
          } else {
            p.playing = false;
            p.loading = false;
            if (!audio.paused) audio.pause();
          }
        }
      } else {
        syncGuestToJam(clamped, !!jam.playing, duration);
      }
    }
  }
  updatePlayerUI();
  updateCurrentRows();
  if (state.np.open) {
    if (state.np.tab === 'queue') renderNpTab();
  }
  window.dispatchEvent(new CustomEvent('musify:jam-change'));
}

// Keep a listener's audio close to the owner's reported time. Small gaps are
// corrected by a tiny speed change so the song never jumps. A large gap is
// fixed with one seek.
function syncGuestToJam(expected, playing, duration) {
  const now = Date.now();
  const clamped = duration > 0 ? Math.min(expected, Math.max(0, duration - 0.05)) : expected;
  if (audio.readyState < 1) {
    audio.playbackRate = 1;
    p.pendingSeek = clamped;
    p.currentTime = clamped;
    if (playing) {
      if (audio.paused && !audio.ended && now - jamPlayAttemptAt > 2000) {
        jamPlayAttemptAt = now;
        attemptPlay(true);
      }
    } else {
      p.playing = false;
      p.loading = false;
      if (!audio.paused) audio.pause();
    }
    return;
  }
  const current = Number(audio.currentTime) || 0;
  const drift = clamped - current;
  if (!playing) {
    audio.playbackRate = 1;
    if (Math.abs(drift) > 0.25) {
      try { audio.currentTime = clamped; } catch { p.pendingSeek = clamped; }
      p.currentTime = clamped;
    }
    p.playing = false;
    p.loading = false;
    if (!audio.paused) audio.pause();
    return;
  }
  if (audio.paused && !audio.ended) {
    audio.playbackRate = 1;
    if (Math.abs(drift) > 0.35) {
      try { audio.currentTime = clamped; } catch { p.pendingSeek = clamped; }
    }
    p.currentTime = clamped;
    if (now - jamPlayAttemptAt > 2000) {
      jamPlayAttemptAt = now;
      attemptPlay(true);
    }
    return;
  }
  if (Math.abs(drift) > 1.5) {
    if (now - jamLastHardSeekAt > 1500) {
      jamLastHardSeekAt = now;
      try { audio.currentTime = clamped; } catch { p.pendingSeek = clamped; }
      p.currentTime = clamped;
    }
    audio.playbackRate = 1;
  } else if (Math.abs(drift) > 0.08) {
    audio.playbackRate = Math.max(0.96, Math.min(1.04, 1 + drift * 0.15));
  } else {
    audio.playbackRate = 1;
  }
}

// ── Transport ───────────────────────────────────────────────────────────────
// The device that presses a control last takes over shared playback. Other
// devices go silent and follow it until one of them presses a control too.
function localPause() {
  audio.pause();
  p.playing = false;
  p.loading = false;
  els.app.classList.remove('is-playing');
  updatePlayerUI();
  updateMediaSession();
  markLocalChange();
  persistStateSoon();
}

function localPlay() {
  const cur = currentTrack();
  if (!cur) {
    if (p.queue.length) loadTrack(Math.max(0, p.index), true, { startAt: p.currentTime || 0 });
    else { toast('Search for a song to start listening.', '', 'search'); navigate('/search'); }
    return;
  }
  if (state.video.open) closeVideo();
  if (p.loadedId !== cur.id) {
    loadTrack(p.index, true, { startAt: p.currentTime || 0 });
    return;
  }
  if (audio.ended || (p.duration > 0 && p.currentTime >= p.duration - 0.05 && !p.playing)) {
    try { audio.currentTime = 0; p.currentTime = 0; } catch { /* ignore */ }
  }
  p.loading = true;
  updatePlayerUI();
  attemptPlay();
}

export function togglePlay() {
  if (state.jam.active) {
    const jam = state.jam.state;
    if (!jam || !jam.queue || !jam.queue.length) {
      toast('The jam queue is empty. Add a song first.', '', 'queue');
      return;
    }
    if (state.jam.role !== 'owner') {
      if (jam.playing) {
        if (audio.paused) {
          const cur = currentTrack();
          const expected = expectedJamPosition();
          if (cur && p.loadedId !== cur.id) {
            loadTrack(p.index, true, { startAt: expected });
          } else {
            const duration = currentDuration();
            const target = duration > 0 ? Math.min(expected, Math.max(0, duration - 0.05)) : expected;
            try { audio.currentTime = target; } catch { /* ignore */ }
            p.currentTime = target;
            p.loading = true;
            updatePlayerUI();
            attemptPlay();
          }
        } else {
          toast('Only the jam owner can pause playback.', '', 'user', 1800);
        }
      } else {
        toast('Only the jam owner can start playback.', '', 'user', 1800);
      }
      return;
    }
    const cur = currentTrack();
    const position = p.loadedId === cur?.id ? (audio.currentTime || p.currentTime || 0) : expectedJamPosition();
    jamLocalActionAt = Date.now();
    if (jam.playing) {
      if (p.loadedId === cur?.id && audio.readyState >= 1) {
        try { audio.currentTime = position; } catch { /* ignore */ }
      }
      p.playing = false;
      p.loading = false;
      if (!audio.paused) audio.pause();
      updatePlayerUI();
      jamOwnerAction('pause', { position });
    } else {
      if (cur && p.loadedId !== cur.id) {
        loadTrack(p.index, true, { startAt: position });
      } else if (cur) {
        p.loading = true;
        updatePlayerUI();
        attemptPlay();
      }
      jamOwnerAction('play', { position });
    }
    return;
  }
  if (sharedDeviceMode() && !state.devices.isOutput) {
    const wasPlaying = state.devices.sharedActive ? state.devices.sharedPlaying : false;
    becomeOutput({ deferPush: true }).then((ok) => {
      if (!ok) return;
      if (wasPlaying) localPause();
      else localPlay();
    });
    return;
  }
  if (p.playing) { localPause(); return; }
  localPlay();
}

export function nextTrack(auto = false) {
  if (state.jam.active) {
    if (state.jam.role !== 'owner') {
      if (!auto) toast('Only the jam owner can change the song.', '', 'user', 1800);
      return false;
    }
    jamOwnerAction('next');
    return true;
  }
  if (sharedDeviceMode() && !state.devices.isOutput) {
    becomeOutput({ deferPush: true }).then((ok) => { if (ok) nextTrack(auto); });
    return true;
  }
  const cur = currentTrack();
  if (!cur) return false;
  const [target, replay] = nextIndexFor(auto);
  if (replay) {
    if (p.loadedId !== cur.id) loadTrack(p.index, true, { startAt: 0 });
    else { audio.currentTime = 0; attemptPlay(); }
    return true;
  }
  if (target == null) {
    if (continueAtQueueEnd(auto)) {
      persistStateNow();
      return true;
    }
    p.playing = false; p.currentTime = p.duration || 0; updatePlayerUI();
    if (!auto) toast('End of queue.', '', 'queue');
    persistStateNow();
    return false;
  }
  loadTrack(target, true, { startAt: 0 });
  return true;
}

export function prevTrack() {
  if (state.jam.active) {
    if (state.jam.role !== 'owner') {
      toast('Only the jam owner can change the song.', '', 'user', 1800);
      return;
    }
    jamOwnerAction('prev');
    return;
  }
  if (sharedDeviceMode() && !state.devices.isOutput) {
    becomeOutput({ deferPush: true }).then((ok) => { if (ok) prevTrack(); });
    return;
  }
  const cur = currentTrack();
  if (!cur) return;
  const now = p.loadedId === cur.id && audio.readyState >= 1 ? audio.currentTime : (p.currentTime || 0);
  if (now > 3.5) { seekTo(0); return; }
  const pos = p.order.indexOf(p.index);
  let target = null;
  if (pos > 0) {
    for (let i = pos - 1; i >= 0; i -= 1) {
      const index = p.order[i];
      const track = p.queue[index];
      if (canPlayQueuedTrack(track)) { target = index; break; }
    }
  }
  if (target === null && p.repeat === 'all' && p.order.length) {
    for (let i = p.order.length - 1; i >= 0; i -= 1) {
      if (i === pos) continue;
      const index = p.order[i];
      const track = p.queue[index];
      if (canPlayQueuedTrack(track)) { target = index; break; }
    }
  }
  if (target === null) target = p.index;
  if (target !== p.index) loadTrack(target, true, { startAt: 0 });
  else if (p.loadedId !== cur.id) loadTrack(p.index, true, { startAt: 0 });
  else seekTo(0);
}

export function toggleShuffle() {
  if (state.jam.active) {
    toast('Shuffle is not available in a jam.', '', 'user', 1800);
    return;
  }
  p.shuffle = !p.shuffle;
  buildOrder();
  resetHistoryContinuation();
  updatePlayerUI();
  persistStateSoon();
  prefetchUpcoming();
  if (state.np.open && state.np.tab === 'queue') renderNpTab();
  toast(p.shuffle ? 'Shuffle on' : 'Shuffle off', '', 'shuffle', 1500);
}

export function cycleRepeat() {
  if (state.jam.active) {
    toast('Repeat is not available in a jam.', '', 'user', 1800);
    return;
  }
  p.repeat = { off: 'all', all: 'one', one: 'off' }[p.repeat] || 'off';
  resetHistoryContinuation();
  updatePlayerUI();
  persistStateSoon();
  prefetchUpcoming();
  maybePrefetchHistoryContinuation();
  toast(p.repeat === 'off' ? 'Repeat off' : p.repeat === 'all' ? 'Repeat queue' : 'Repeat one song', '', 'repeat', 1500);
}

export function seekTo(seconds) {
  const cur = currentTrack();
  if (!cur) return;
  let target = Math.max(0, Number(seconds) || 0);
  const duration = Number.isFinite(p.duration) && p.duration > 0 ? p.duration : 0;
  if (duration && target > duration) target = Math.max(0, duration - 0.05);
  if (state.jam.active) {
    if (state.jam.role !== 'owner') {
      toast('Only the jam owner can seek.', '', 'user', 1800);
      return;
    }
    jamLocalActionAt = Date.now();
    if (p.loadedId !== cur.id) {
      loadTrack(p.index, true, { startAt: target });
    } else if (audio.readyState >= 1) {
      try { audio.currentTime = target; } catch { p.pendingSeek = target; }
    } else {
      p.pendingSeek = target;
    }
    p.currentTime = target;
    updateProgressUI();
    highlightLyrics();
    jamOwnerAction('seek', { position: target });
    return;
  }
  if (sharedDeviceMode() && !state.devices.isOutput) {
    becomeOutput({ deferPush: true }).then((ok) => { if (ok) seekTo(target); });
    return;
  }
  if (p.loadedId !== cur.id) {
    loadTrack(p.index, true, { startAt: target });
    return;
  }
  if (audio.readyState >= 1) {
    try { audio.currentTime = target; } catch { p.pendingSeek = target; }
  } else {
    p.pendingSeek = target;
  }
  p.currentTime = target;
  updateProgressUI();
  highlightLyrics();
  markLocalChange();
  persistStateSoon();
}

export function seekBy(delta) {
  const cur = currentTrack();
  if (!cur) return;
  const now = p.loadedId === cur.id ? audio.currentTime : p.currentTime;
  seekTo((now || 0) + delta);
}

export function setVolume(value) {
  const volume = Math.max(0, Math.min(1, Number(value) || 0));
  p.volume = volume;
  if (volume > 0) p.muted = false;
  audio.volume = volume;
  audio.muted = p.muted;
  updateVolumeUI();
  persistStateSoon();
}

export function toggleMute() {
  p.muted = !p.muted;
  audio.muted = p.muted;
  updateVolumeUI();
}

// ── Queue commands ──────────────────────────────────────────────────────────
export async function playQueue(tracks, startIndex = 0, source = null, { shuffle = null, autoplay = true } = {}) {
  const raw = (tracks || []).filter((track) => track && track.id).map(rememberTrack);
  const rawStart = Math.max(0, Math.min(raw.length - 1, Number(startIndex) || 0));
  const selected = raw[rawStart];
  const allowDisliked = isDislikedPlaylistSource(source);
  explicitDislikedIds.clear();
  // Keep the song the user picked, even if it is disliked. Other disliked songs
  // stay out of the queue unless this is the Disliked Songs playlist.
  const clean = allowDisliked ? raw : raw.filter((track) => !isDisliked(track.id) || (selected && track.id === selected.id));
  if (!clean.length) {
    toast(raw.length ? 'All songs here are in Disliked Songs. Remove the dislike to play them.' : 'No playable songs here.');
    return false;
  }
  if (selected && isDisliked(selected.id)) explicitDislikedIds.add(selected.id);
  let start = Math.min(rawStart, clean.length - 1);
  if (selected) {
    const at = clean.findIndex((track) => track.id === selected.id);
    if (at >= 0) start = at;
  }
  if (state.jam.active) {
    if (state.jam.role === 'owner') {
      try {
        const data = await jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}/queue/replace`, {
          method: 'POST', body: { tracks: clean, index: start, playing: !!autoplay, position: 0 },
        });
        if (data && data.jam) applyJamPlayback(data.jam);
        toast(clean.length === 1 ? `Playing "${clean[0].title || 'song'}" for the jam` : `Playing ${clean.length} songs for the jam`, '', 'play', 1600);
        return true;
      } catch (error) {
        toast(error.message || 'Could not update the jam queue.', 'error');
        return false;
      }
    }
    try {
      const data = await jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}/queue`, {
        method: 'POST', body: { tracks: clean },
      });
      if (data && data.jam) applyJamPlayback(data.jam);
      toast(clean.length === 1 ? `Added "${clean[0].title || 'song'}" to the jam queue` : `Added ${clean.length} songs to the jam queue`, '', 'queue');
      return true;
    } catch (error) {
      toast(error.message || 'Could not add to the jam queue.', 'error');
      return false;
    }
  }
  if (sharedDeviceMode() && !state.devices.isOutput) {
    await becomeOutput({ skipPlayback: true });
  }
  if (shuffle === true) p.shuffle = true;
  if (shuffle === false) p.shuffle = false;
  if (!(source && source.type === 'history')) resetHistoryContinuation();
  p.queue = clean;
  p.index = start;
  p.source = source || { type: 'collection', id: '', title: 'Queue' };
  p.source = { type: p.source.type || 'collection', id: p.source.id || '', title: p.source.title || 'Queue' };
  if (p.source.type !== 'radio') state.np.radio = null;
  buildOrder();
  startAudio(p.index, 0, false, autoplay);
  return true;
}

export async function playAtIndex(index) {
  if (state.jam.active) {
    if (state.jam.role !== 'owner') {
      toast('Only the jam owner can change the playing song.', '', 'user', 1800);
      return;
    }
    await jamOwnerAction('jump', { index, playing: true });
    if (state.np.open && state.np.tab !== 'lyrics') renderNpTab();
    return;
  }
  if (sharedDeviceMode() && !state.devices.isOutput) {
    await becomeOutput({ skipPlayback: true });
  }
  if (!(index >= 0 && index < p.queue.length)) return;
  if (state.video.open) closeVideo();
  startAudio(index, 0, false, true);
  if (state.np.open && state.np.tab !== 'lyrics') renderNpTab();
}

export async function addToQueue(track, nextUp = false) {
  if (!track || !track.id) return;
  rememberTrack(track);
  if (isDisliked(track.id)) explicitDislikedIds.add(track.id);
  if (state.jam.active) {
    const body = { track };
    const jam = state.jam.state;
    if (nextUp && jam && Array.isArray(jam.queue) && jam.queue.length && jam.index >= 0) {
      body.index = Math.min(jam.queue.length, jam.index + 1);
    }
    try {
      const data = await jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}/queue`, { method: 'POST', body });
      if (data && data.jam) applyJamPlayback(data.jam);
      toast(nextUp ? `"${track.title}" will play next in the jam` : `Added "${track.title}" to the jam queue`, '', 'queue');
    } catch (error) {
      toast(error.message || 'Could not add to the jam queue.', 'error');
    }
    return;
  }
  if (!p.queue.length) {
    playQueue([track], 0, { type: 'track', id: track.id, title: track.title });
    toast(nextUp ? 'Playing next' : 'Playing', '', 'play', 1400);
    return;
  }
  const newIndex = p.queue.length;
  p.queue.push(track);
  if (p.index < 0) { p.index = newIndex; p.order = [newIndex]; }
  else if (nextUp && p.order.includes(p.index)) {
    const at = p.order.indexOf(p.index) + 1;
    p.order.splice(at, 0, newIndex);
  } else p.order.push(newIndex);
  updatePlayerUI();
  if (state.np.open && state.np.tab === 'queue') renderNpTab();
  persistStateSoon();
  toast(nextUp ? `"${track.title}" will play next` : `Added "${track.title}" to queue`, '', 'queue');
}

export async function removeQueueIndex(index) {
  if (!(index >= 0 && index < p.queue.length)) return;
  resetHistoryContinuation();
  if (state.jam.active) {
    try {
      const data = await jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}/queue/remove`, {
        method: 'POST', body: { index },
      });
      if (data && data.jam) applyJamPlayback(data.jam);
    } catch (error) {
      toast(error.message || 'Could not remove the song.', 'error');
    }
    return;
  }
  const wasCurrent = index === p.index;
  const wasPlaying = p.playing;
  const [removedTrack] = p.queue.splice(index, 1);
  if (removedTrack) explicitDislikedIds.delete(removedTrack.id);
  const newOrder = [];
  let newIndex = p.index;
  for (const old of p.order) {
    if (old === index) continue;
    const mapped = old > index ? old - 1 : old;
    if (mapped >= 0 && mapped < p.queue.length) newOrder.push(mapped);
    if (old === p.index) newIndex = mapped;
  }
  p.order = newOrder;
  if (!p.queue.length) {
    p.index = -1; p.order = []; p.source = null; p.loadedId = null; p.playing = false; p.loading = false;
    p.currentTime = 0; p.duration = 0;
    explicitDislikedIds.clear();
    audio.pause(); audio.removeAttribute('src'); audio.load();
    updatePlayerUI(); refreshLikeUI(); updateCurrentRows(); renderNpTab(); updateNp(); persistStateNow();
    return;
  }
  if (wasCurrent) {
    // Next up is the first remaining song in the play order: in shuffle that is
    // p.order[0], otherwise it is the song that took the removed slot.
    if (p.shuffle && p.order.length) newIndex = p.order[0];
    else if (newIndex < 0 || newIndex >= p.queue.length) newIndex = Math.max(0, Math.min(index, p.queue.length - 1));
    p.index = newIndex;
    if (!p.order.includes(p.index)) p.order.push(p.index);
    startAudio(p.index, 0, false, wasPlaying);
  } else {
    p.index = newIndex;
    if (p.index >= 0 && !p.order.includes(p.index)) p.order.push(p.index);
    persistStateSoon();
    updatePlayerUI();
  }
  if (state.np.open && state.np.tab === 'queue') renderNpTab();
}

export async function clearQueue() {
  if (state.jam.active) {
    if (state.jam.role !== 'owner') {
      toast('Only the jam owner can clear the queue.', '', 'user', 1800);
      return;
    }
    try {
      const data = await jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}/queue/replace`, {
        method: 'POST', body: { tracks: [], index: 0, playing: false, position: 0 },
      });
      if (data && data.jam) applyJamPlayback(data.jam);
      toast('Jam queue cleared', '', 'trash', 1500);
    } catch (error) {
      toast(error.message || 'Could not clear the jam queue.', 'error');
    }
    return;
  }
  resetHistoryContinuation();
  p.queue = []; p.index = -1; p.order = []; p.source = null; p.loadedId = null;
  p.playing = false; p.loading = false; p.currentTime = 0; p.duration = 0;
  explicitDislikedIds.clear();
  state.np.radio = null;
  audio.pause(); audio.removeAttribute('src'); audio.load();
  updatePlayerUI(); refreshLikeUI(); updateCurrentRows(); updateNp(); renderNpTab(); persistStateNow();
  toast('Queue cleared', '', 'trash', 1500);
}

export async function moveQueue(fromIndex, toIndex) {
  if (!(fromIndex >= 0 && fromIndex < p.queue.length && toIndex >= 0 && toIndex < p.queue.length) || fromIndex === toIndex) return false;
  if (state.jam.active) {
    try {
      const data = await jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}/queue/move`, {
        method: 'POST', body: { from: fromIndex, to: toIndex },
      });
      if (data && data.jam) applyJamPlayback(data.jam);
      return true;
    } catch (error) {
      toast(error.message || 'Could not reorder the jam queue.', 'error');
      return false;
    }
  }
  if (p.shuffle) return false;
  if (fromIndex === p.index || toIndex === p.index) return false; // current song stays put
  const [moved] = p.queue.splice(fromIndex, 1);
  p.queue.splice(toIndex, 0, moved);
  const current = currentTrack();
  p.index = p.queue.indexOf(current);
  p.order = p.queue.map((_, i) => i);
  if (state.np.open && state.np.tab === 'queue') renderNpTab();
  persistStateSoon();
  return true;
}

// ── Progress, volume and player bar ────────────────────────────────────────
function currentDuration() {
  const cur = currentTrack();
  if (!cur) return 0;
  if (p.loadedId === cur.id && Number.isFinite(audio.duration) && audio.duration > 0) return audio.duration;
  return Number(p.duration) || 0;
}

function updateProgressUI() {
  const cur = currentTrack();
  const duration = currentDuration();
  const current = cur ? Math.max(0, Math.min(Number(p.currentTime) || 0, duration || Number(p.currentTime) || 0)) : 0;
  const pct = duration > 0 ? Math.min(100, (current / duration) * 100) : 0;
  for (const seek of $$('.js-seek')) {
    seek.max = duration > 0 ? String(duration) : '100';
    seek.value = duration > 0 ? String(current) : '0';
    seek.style.setProperty('--fill', `${pct}%`);
    seek.disabled = !cur || duration <= 0;
  }
  for (const el of $$('.js-cur')) el.textContent = fmtTime(current);
  for (const el of $$('.js-dur')) el.textContent = duration > 0 ? fmtTime(duration) : '0:00';
  const mobileFill = $('#mobile-progress-fill');
  if (mobileFill) mobileFill.style.width = `${pct}%`;
  updateMediaPosition(duration, current);
}

function updateVolumeUI() {
  const shown = p.muted ? 0 : p.volume;
  for (const slider of $$('.js-volume')) {
    slider.value = String(shown);
    slider.style.setProperty('--fill', `${Math.round(shown * 100)}%`);
  }
  for (const mute of $$('.js-mute')) {
    mute.classList.toggle('is-active', p.muted || p.volume === 0);
    setUse(mute, p.muted || p.volume === 0 ? 'mute' : 'volume');
    mute.title = p.muted ? 'Unmute' : 'Mute';
    mute.setAttribute('aria-label', p.muted ? 'Unmute' : 'Mute');
  }
}

function updateArtImage(img, fallback, url) {
  if (!img) return;
  if (url) {
    img.onerror = () => { img.hidden = true; img.removeAttribute('src'); if (fallback) fallback.hidden = false; };
    img.onload = () => { img.hidden = false; if (fallback) fallback.hidden = true; };
    img.src = url;
    img.hidden = false;
    if (fallback) fallback.hidden = true;
  } else {
    img.onerror = null;
    img.onload = null;
    img.hidden = true;
    img.removeAttribute('src');
    if (fallback) fallback.hidden = false;
  }
}

function updateTransportUI() {
  const playingNow = transportPlaying();
  for (const button of $$('.js-play')) {
    setUse(button, playingNow ? 'pause' : 'play');
    button.title = playingNow ? 'Pause' : 'Play';
    button.setAttribute('aria-label', playingNow ? 'Pause' : 'Play');
  }
  for (const button of $$('.js-shuffle')) {
    button.classList.toggle('is-active', p.shuffle);
    button.setAttribute('aria-pressed', String(p.shuffle));
    button.title = p.shuffle ? 'Shuffle on' : 'Shuffle off';
  }
  for (const button of $$('.js-repeat')) {
    button.classList.toggle('is-active', p.repeat !== 'off');
    setUse(button, p.repeat === 'one' ? 'repeat-one' : 'repeat');
    button.title = p.repeat === 'off' ? 'Repeat off' : p.repeat === 'all' ? 'Repeat queue' : 'Repeat one song';
    button.setAttribute('aria-label', button.title);
  }
  $$('.js-queue').forEach((b) => b.classList.toggle('is-active', state.np.open && state.np.tab === 'queue'));
  $$('.js-lyrics').forEach((b) => b.classList.toggle('is-active', state.np.open && state.np.tab === 'lyrics'));
  $$('.js-video').forEach((b) => b.classList.toggle('is-active', state.video.open));
  $$('.js-devices').forEach((b) => b.classList.toggle('is-active', state.devices.list.length > 1 && state.devices.isOutput));
}

export function updateCurrentRows() {
  const cur = currentTrack();
  for (const row of $$('.track-row')) row.classList.toggle('is-current', !!cur && row.dataset.id === cur.id);
}

export function updatePlayerUI() {
  const cur = currentTrack();
  const barTitle = $('#bar-title');
  const barArtist = $('#bar-artist');
  if (barTitle) barTitle.textContent = cur ? (cur.title || 'Untitled') : 'Nothing playing';
  if (barArtist) barArtist.textContent = cur ? (cur.artist || 'Unknown artist') : 'Pick a song to start';
  updateArtImage($('#bar-art'), $('#bar-art-fallback'), cur ? (cur.thumbnail || cur.thumbnailUrl) : '');
  refreshLikeUI();
  updateTransportUI();
  updateVolumeUI();
  updateProgressUI();
  els.app.classList.toggle('is-playing', transportPlaying());
  document.title = cur ? `${cur.title} • ${cur.artist || 'Musify'} • Musify` : 'Musify';
  updateNp();
  updateMediaSession();
}

// ── Media Session: lock screen, notification and hardware keys ──────────────
function updateMediaSession() {
  if (!('mediaSession' in navigator)) return;
  const cur = currentTrack();
  try {
    if (!cur) {
      navigator.mediaSession.metadata = null;
      navigator.mediaSession.playbackState = 'none';
      return;
    }
    const artwork = [];
    const art = cur.thumbnail || cur.thumbnailUrl;
    if (art) artwork.push({ src: art, sizes: '512x512', type: 'image/jpeg' });
    navigator.mediaSession.metadata = new MediaMetadata({
      title: cur.title || '', artist: cur.artist || '', album: cur.album?.name || '', artwork,
    });
    navigator.mediaSession.playbackState = p.playing ? 'playing' : (p.loadedId === cur.id ? 'paused' : 'none');
  } catch { /* Older browsers. */ }
  updateMediaPosition();
}

function updateMediaPosition(duration = currentDuration(), current = p.currentTime || 0) {
  if (!('mediaSession' in navigator) || typeof navigator.mediaSession.setPositionState !== 'function') return;
  if (!(duration > 0) || !Number.isFinite(duration) || !currentTrack()) return;
  try {
    navigator.mediaSession.setPositionState({ duration, playbackRate: audio.playbackRate || 1, position: Math.max(0, Math.min(current, duration)) });
  } catch { /* ignore */ }
}

function setupMediaSession() {
  if (!('mediaSession' in navigator)) return;
  const ms = navigator.mediaSession;
  const safe = (action, handler) => { try { ms.setActionHandler(action, handler); } catch { /* unsupported action */ } };
  safe('play', () => { if (currentTrack() && !transportPlaying()) togglePlay(); });
  safe('pause', () => { if (transportPlaying()) togglePlay(); });
  safe('previoustrack', () => prevTrack());
  safe('nexttrack', () => nextTrack());
  safe('seekto', (details) => { if (details && typeof details.seekTime === 'number') seekTo(details.seekTime); });
  safe('seekbackward', (details) => seekBy(-((details && details.seekOffset) || 10)));
  safe('seekforward', (details) => seekBy((details && details.seekOffset) || 10));
  safe('stop', () => { audio.pause(); });
}

// ── Now playing overlay ─────────────────────────────────────────────────────
function syncNpTabs() {
  for (const tab of $$('.np-tab')) {
    const active = tab.dataset.tab === state.np.tab;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', String(active));
  }
}

export function updateNp() {
  const cur = currentTrack();
  const title = $('#np-title');
  const artist = $('#np-artist');
  const source = $('#np-source');
  const bg = $('#np-bg');
  if (title) title.textContent = cur ? (cur.title || 'Untitled') : 'Nothing playing';
  if (artist) artist.textContent = cur ? (cur.artist || 'Unknown artist') : 'Pick a song to start';
  if (source) {
    const from = p.source && p.source.title;
    source.textContent = cur ? (from ? `Playing from ${from}` : 'Now playing') : 'Now playing';
  }
  const art = cur ? (cur.thumbnail || cur.thumbnailUrl) : '';
  updateArtImage($('#np-art'), $('#np-art-fallback'), art);
  if (bg) bg.style.backgroundImage = art ? `url("${String(art).replace(/"/g, '%22')}")` : 'none';
  refreshLikeUI();
}

export function openNp(tab = null) {
  state.np.open = true;
  if (tab === 'lyrics' || tab === 'queue' || tab === 'radio') state.np.tab = tab;
  els.npOverlay.classList.remove('hidden');
  syncNpTabs();
  updateNp();
  updateTransportUI();
  renderNpTab();
  if (state.np.tab === 'lyrics' && currentTrack()) loadLyrics(currentTrack().id);
}

export function closeNp() {
  state.np.open = false;
  els.npOverlay.classList.add('hidden');
  updateTransportUI();
}

export function setNpTab(tab) {
  if (!['lyrics', 'queue', 'radio'].includes(tab)) return;
  state.np.tab = tab;
  syncNpTabs();
  updateTransportUI();
  renderNpTab();
  if (tab === 'lyrics' && currentTrack()) loadLyrics(currentTrack().id);
}

function loadLyricOffset(id) {
  try {
    const raw = localStorage.getItem(`${LYRIC_OFFSET_PREFIX}${id}`);
    const value = Number(raw);
    if (!Number.isFinite(value)) return 0;
    return Math.max(-30000, Math.min(30000, Math.round(value)));
  } catch { return 0; }
}

function saveLyricOffset(id, value) {
  try { localStorage.setItem(`${LYRIC_OFFSET_PREFIX}${id}`, String(Math.round(value))); } catch { /* ignore */ }
}

function formatLyricOffset(ms) {
  const value = Number(ms) || 0;
  return `${value > 0 ? '+' : ''}${(value / 1000).toFixed(1)}s`;
}

export async function loadLyrics(id, force = false) {
  if (!id) return;
  const existing = state.np.lyrics;
  if (!force && existing && existing.id === id && (existing.loading || existing.data || existing.error)) {
    if (state.np.open && state.np.tab === 'lyrics') renderNpTab();
    return;
  }
  const seq = ++state.np.lyricsSeq;
  state.np.lyricsOffset = loadLyricOffset(id);
  state.np.lyrics = { id, loading: true, data: null, error: null };
  state.np.lyricIndex = -1;
  if (state.np.open && state.np.tab === 'lyrics') renderNpTab();
  const track = currentTrack();
  const params = new URLSearchParams();
  if (track && track.id === id) {
    const artists = [];
    if (Array.isArray(track.artists)) {
      for (const item of track.artists) artists.push(item && typeof item === 'object' ? item.name : item);
    }
    if (track.artist) artists.push(track.artist);
    const title = cleanTitle(track.title, artists);
    if (title) params.set('title', title);
    if (track.artist) params.set('artist', track.artist);
    if (track.duration) params.set('duration', String(track.duration));
  }
  const suffix = params.toString();
  try {
    const data = await apiFetch(`/api/lyrics/${encodeURIComponent(id)}${suffix ? `?${suffix}` : ''}`);
    if (seq !== state.np.lyricsSeq) return;
    state.np.lyrics = { id, loading: false, data, error: null };
  } catch (error) {
    if (seq !== state.np.lyricsSeq) return;
    state.np.lyrics = { id, loading: false, data: null, error: error.message || 'Lyrics could not be loaded.' };
  }
  if (state.np.open && state.np.tab === 'lyrics' && currentTrack()?.id === id) {
    renderNpTab();
    highlightLyrics();
  }
}

export function changeLyricOffset(delta) {
  const lyrics = state.np.lyrics;
  if (!lyrics || !lyrics.data || !lyrics.data.hasTimestamps) return;
  const current = Number(state.np.lyricsOffset) || 0;
  const next = Math.max(-30000, Math.min(30000, Math.round(current + (Number(delta) || 0))));
  if (next === current) return;
  state.np.lyricsOffset = next;
  if (lyrics.id) saveLyricOffset(lyrics.id, next);
  state.np.lyricIndex = -1;
  if (state.np.open && state.np.tab === 'lyrics') {
    const top = els.npTabBody ? els.npTabBody.scrollTop : 0;
    renderNpTab();
    if (els.npTabBody && !state.np.lyricsFollow) els.npTabBody.scrollTop = top;
  }
  highlightLyrics();
}

export function toggleLyricsFollow() {
  state.np.lyricsFollow = !state.np.lyricsFollow;
  state.np.lyricIndex = -1;
  if (state.np.open && state.np.tab === 'lyrics') {
    const top = els.npTabBody ? els.npTabBody.scrollTop : 0;
    renderNpTab();
    if (!state.np.lyricsFollow && els.npTabBody) els.npTabBody.scrollTop = top;
  }
  highlightLyrics();
}

export function seekToLyric(startMs) {
  const offset = Number(state.np.lyricsOffset) || 0;
  const target = Math.max(0, (Number(startMs) || 0) + offset) / 1000;
  state.np.lyricsFollow = true;
  seekTo(target);
}

function lyricPositionMs() {
  const cur = currentTrack();
  if (!cur) return 0;
  if (mirroringShared()) return Math.max(0, Number(p.currentTime ?? p.position) || 0) * 1000;
  return (p.loadedId === cur.id ? Math.max(0, Number(p.currentTime) || 0) : 0) * 1000;
}

function highlightLyrics() {
  if (!state.np.open || state.np.tab !== 'lyrics') return;
  const lyrics = state.np.lyrics;
  if (!lyrics || !lyrics.data || !lyrics.data.hasTimestamps) return;
  const lines = lyrics.data.lines || [];
  const positionMs = lyricPositionMs();
  const ms = positionMs - (Number(state.np.lyricsOffset) || 0);
  let index = -1;
  for (let i = 0; i < lines.length; i += 1) {
    const start = lines[i].start;
    if (start !== null && start !== undefined && start <= ms) index = i;
    else if (start !== null && start !== undefined && start > ms) break;
  }
  if (index === state.np.lyricIndex) return;
  state.np.lyricIndex = index;
  const nodes = $$('.lyrics-line', els.npTabBody);
  nodes.forEach((node, i) => node.classList.toggle('active', i === index));
  if (index >= 0 && nodes[index] && state.np.lyricsFollow && els.npTabBody) {
    const container = els.npTabBody;
    const boxRect = container.getBoundingClientRect();
    const nodeRect = nodes[index].getBoundingClientRect();
    const maxTop = Math.max(0, container.scrollHeight - container.clientHeight);
    const target = container.scrollTop + (nodeRect.top - boxRect.top) - (boxRect.height - nodeRect.height) / 2;
    const top = Math.max(0, Math.min(maxTop, target));
    try {
      container.scrollTo({ top, behavior: 'smooth' });
    } catch {
      container.scrollTop = top;
    }
  }
}

function queueEntries() {
  if (!p.queue.length || p.index < 0) return [];
  const pos = p.order.indexOf(p.index);
  const upcoming = pos >= 0 ? p.order.slice(pos + 1) : [];
  return [{ index: p.index, current: true }, ...upcoming.map((index) => ({ index, current: false }))];
}

function queueRowHTML(entry, position) {
  const track = rememberTrack(p.queue[entry.index]);
  if (!track) return '';
  const draggable = !entry.current && !p.shuffle;
  const actions = entry.current ? '' : `<button class="icon-btn" data-action="queue-remove" data-index="${entry.index}" title="Remove from queue" aria-label="Remove from queue">${icon('close')}</button>`;
  const handle = draggable ? `<span class="drag-handle" title="Drag to reorder">${icon('queue')}</span>` : '';
  const downloaded = isPermanentlyDownloaded(track.id);
  const percent = prefetchPercentFor(track.id);
  const saving = isPrefetching(track.id);
  const cacheLabel = downloaded ? 'Downloaded' : percent >= 100 ? 'Saved' : saving ? 'Saving…' : 'Cache';
  const cacheTitle = downloaded ? 'Permanently downloaded' : percent >= 100 ? 'Saved in temporary cache' : saving ? 'Saving on this device' : 'Save this song in the temporary cache';
  return `<div class="queue-row${entry.current ? ' current' : ''}" data-index="${entry.index}" data-action="queue-play"${draggable ? ' draggable="true"' : ''}>
    ${handle}
    <span class="q-index">${entry.current ? icon('volume') : position}</span>
    <span class="track-art art-wrap">${artContents(track)}</span>
    <span class="q-text"><span class="q-title">${esc(track.title || 'Untitled')}</span><span class="q-sub">${esc(track.artist || '')}${track.album?.name ? ` · ${esc(track.album.name)}` : ''}</span></span>
    <span class="queue-cache" data-track-id="${esc(track.id)}">
      <span class="cache-pct">${downloaded ? 'Downloaded' : `${percent}% cached`}</span>
      <button class="cache-btn" type="button" data-action="cache-track" data-id="${esc(track.id)}" title="${cacheTitle}" aria-label="${cacheTitle}"${downloaded || percent >= 100 || saving ? ' disabled' : ''}>${cacheLabel}</button>
    </span>
    <span class="q-actions">${actions}</span>
  </div>`;
}

function lyricsHTML(track) {
  const lyrics = state.np.lyrics;
  if (!lyrics || lyrics.id !== track.id) {
    loadLyrics(track.id);
    return '<div class="lyrics-message">Loading lyrics…</div>';
  }
  if (lyrics.loading) return '<div class="lyrics-message">Loading lyrics…</div>';
  if (lyrics.error) return `<div class="lyrics-message">${esc(lyrics.error)}</div>`;
  const data = lyrics.data || {};
  const lines = data.lines || [];
  if (!lines.length) return '<div class="lyrics-message">No lyrics found for this song yet.</div>';
  const synced = !!data.hasTimestamps;
  const body = lines.map((line, i) => {
    const text = line.text ? esc(line.text) : '&nbsp;';
    const start = line.start === null || line.start === undefined ? '' : line.start;
    const clickable = start !== '' && synced ? ` data-action="lyrics-seek" data-start="${Number(start) || 0}"` : '';
    const placeholder = start === '' || !synced ? ' placeholder' : '';
    return `<p class="lyrics-line${placeholder}" data-index="${i}"${clickable}>${text}</p>`;
  }).join('');
  const offset = Number(state.np.lyricsOffset) || 0;
  const follow = state.np.lyricsFollow !== false;
  const controls = synced ? `<div class="lyrics-controls">
      <button class="lyrics-tool-btn js-lyrics-follow${follow ? ' is-active' : ''}" type="button" data-action="toggle-lyrics-follow" aria-pressed="${follow}" title="${follow ? 'Auto-scroll is on' : 'Auto-scroll is off'}">${icon('queue')}<span>${follow ? 'Follow' : 'Follow off'}</span></button>
      <span class="lyrics-offset" aria-label="Lyrics delay">
        <button class="lyrics-tool-btn" type="button" data-action="lyrics-offset" data-delta="-500" aria-label="Show lyrics 0.5 seconds earlier" title="Lyric earlier">−</button>
        <span class="lyrics-offset-label" title="Lyrics delay">${formatLyricOffset(offset)}</span>
        <button class="lyrics-tool-btn" type="button" data-action="lyrics-offset" data-delta="500" aria-label="Show lyrics 0.5 seconds later" title="Lyric later">+</button>
      </span>
    </div>` : '';
  return `<div class="lyrics-tools"><div class="lyrics-source">${esc(data.source || 'Lyrics')}${synced ? ' · Synced' : ' · Plain text'}</div>${controls}</div><div class="lyrics-box">${body}</div>`;
}

function queueHTML() {
  const entries = queueEntries();
  const upcomingCount = Math.max(0, entries.length - 1);
  const jam = state.jam.active ? state.jam.state : null;
  if (!entries.length) {
    if (jam) return '<div class="lyrics-message">The jam queue is empty. Add songs from a playlist, album or search.</div>';
    return `<div class="lyrics-message">The queue is empty. Play a song, an album or a playlist and it will show up here.</div>`;
  }
  const rows = entries.map((entry, pos) => queueRowHTML(entry, pos + 1)).join('');
  if (jam) {
    const owner = state.jam.role === 'owner';
    const actions = owner
      ? `<button class="pill-btn" type="button" data-action="clear-queue">${icon('trash')}<span>Clear</span></button>`
      : '';
    const note = owner
      ? 'Everyone in the jam can add and reorder songs.'
      : 'Everyone in the jam can add and reorder songs. Only the owner controls play and pause.';
    return `<div class="np-queue-head">
      <div><strong>Jam ${esc(jam.code || state.jam.code)}</strong> · ${plural(upcomingCount, 'song').replace('songs', 'up next').replace('song', 'up next')}</div>
      <div class="np-queue-actions">${actions}</div>
    </div>
    <div class="queue-list" id="queue-list">${rows}</div>
    <div class="lyrics-source">${esc(note)}</div>`;
  }
  return `<div class="np-queue-head">
      <div><strong>Queue</strong> · ${plural(upcomingCount, 'song').replace('songs', 'up next').replace('song', 'up next')}</div>
      <div class="np-queue-actions">
        <button class="pill-btn primary" type="button" data-action="start-radio">${icon('radio')}<span>Song radio</span></button>
        <button class="pill-btn" type="button" data-action="clear-queue">${icon('trash')}<span>Clear</span></button>
      </div>
    </div>
    <div class="queue-list" id="queue-list">${rows}</div>
    ${p.shuffle ? '<div class="lyrics-source">Shuffle is on. Turn it off to drag songs into a new order.</div>' : ''}`;
}

function radioHTML(track) {
  if (state.np.radioLoading) return '<div class="lyrics-message">Building a radio from this song…</div>';
  const radio = state.np.radio;
  if (!radio || !radio.tracks || !radio.tracks.length) {
    return `<div class="radio-panel">
      <p class="radio-intro">Start a radio from <strong>${esc(track.title || 'this song')}</strong>. Musify asks YouTube Music for similar songs and plays them as a new queue.</p>
      <button class="pill-btn primary" type="button" data-action="start-radio">${icon('radio')}<span>Start song radio</span></button>
    </div>`;
  }
  const rows = radio.tracks.slice(0, 30).map((item, i) => {
    const safe = rememberTrack(item);
    return `<div class="queue-row" data-action="radio-play" data-index="${i}">
      <span class="q-index">${i + 1}</span>
      <span class="track-art art-wrap">${artContents(safe)}</span>
      <span class="q-text"><span class="q-title">${esc(safe.title || 'Untitled')}</span><span class="q-sub">${esc(safe.artist || '')}</span></span>
    </div>`;
  }).join('');
  return `<div class="np-queue-head">
      <div><strong>${esc(radio.title || 'Song radio')}</strong> · ${esc(radio.seedTitle || '')}</div>
      <div class="np-queue-actions">
        <button class="pill-btn primary" type="button" data-action="play-radio">${icon('play')}<span>Play radio</span></button>
        <button class="pill-btn" type="button" data-action="start-radio">${icon('radio')}<span>New radio</span></button>
      </div>
    </div>
    <div class="radio-list">${rows}</div>`;
}

export function renderNpTab() {
  if (!els.npTabBody) return;
  syncNpTabs();
  const cur = currentTrack();
  if (!cur) {
    els.npTabBody.innerHTML = '<div class="lyrics-message">Play a song to see its lyrics, queue and radio.</div>';
    return;
  }
  if (state.np.tab === 'lyrics') els.npTabBody.innerHTML = lyricsHTML(cur);
  else if (state.np.tab === 'queue') els.npTabBody.innerHTML = queueHTML();
  else els.npTabBody.innerHTML = radioHTML(cur);
  if (state.np.tab === 'lyrics') highlightLyrics();
}

export async function startRadio(seed = null) {
  const source = seed || currentTrack();
  if (!source) { toast('Play a song first to start a radio.', '', 'radio'); return; }
  if (state.np.radioLoading) return;
  state.np.radioLoading = true;
  if (state.np.open && state.np.tab === 'radio') renderNpTab();
  try {
    const data = await apiFetch(`/api/radio/${encodeURIComponent(source.id)}`);
    const tracks = (data.tracks || []).filter((track) => track && track.id && !isDisliked(track.id)).map(rememberTrack);
    if (!tracks.length) { toast('No playable songs found for this radio.', '', 'radio'); return; }
    const seedAt = tracks.findIndex((track) => track.id === source.id);
    if (seedAt > 0) tracks.unshift(...tracks.splice(seedAt, 1));
    const radio = { seedId: source.id, seedTitle: source.title || 'Song', title: 'Song radio', tracks };
    state.np.radio = radio;
    playQueue(tracks, 0, { type: 'radio', id: source.id, title: `Song radio · ${source.title || ''}` });
    if (state.np.open) renderNpTab();
    toast(`Started radio from "${source.title || 'this song'}"`, '', 'radio');
  } catch (error) {
    toast(error.message || 'Could not start a radio.', 'error');
  } finally {
    state.np.radioLoading = false;
    if (state.np.open && state.np.tab === 'radio') renderNpTab();
  }
}

function historySource() {
  return { type: 'history', id: 'history', title: 'For you · based on your last 20 songs' };
}

function canContinueWithHistory() {
  return !state.jam.active && !(sharedDeviceMode() && !state.devices.isOutput);
}

function remainingQueueSongs() {
  const pos = p.order.indexOf(p.index);
  return pos >= 0 ? Math.max(0, p.order.length - 1 - pos) : 0;
}

async function fetchHistoryQueue() {
  const library = state.library || {};
  const recent = (Array.isArray(library.recent) ? library.recent : [])
    .filter((track) => track && track.id && !isDisliked(track.id))
    .slice(0, HISTORY_WINDOW)
    .map(rememberTrack);
  const seedList = pickHistorySeeds(recent, historyUsedSeeds, 4);
  const cur = currentTrack();
  if (!seedList.length && cur) seedList.push(cur);
  for (const seed of seedList) historyUsedSeeds.add(seed.id);
  const radioLists = state.offline ? [] : await Promise.all(seedList.map(async (seed) => {
    try {
      const data = await apiFetch(`/api/radio/${encodeURIComponent(seed.id)}`);
      return (data.tracks || []).filter((track) => track && track.id && !isDisliked(track.id)).map(rememberTrack);
    } catch {
      return [];
    }
  }));
  const exclude = new Set([...p.queue.map((track) => track.id), ...state.dislikedIds, ...historyGeneratedIds]);
  const tracks = buildHistoryQueue({ recent, radioLists, exclude, limit: 20 });
  for (const track of tracks) historyGeneratedIds.add(track.id);
  while (historyGeneratedIds.size > 150) {
    historyGeneratedIds.delete(historyGeneratedIds.values().next().value);
  }
  return tracks;
}

function startHistoryQueue(tracks) {
  if (!tracks || !tracks.length) return false;
  historyNext = null;
  playQueue(tracks, 0, historySource());
  toast('Continuing with music based on your last 20 songs', '', 'radio', 2400);
  return true;
}

function loadHistoryContinuation({ playNow = false } = {}) {
  if (historyLoading) {
    if (playNow) {
      historyPlayNow = true;
      p.playing = false;
      p.loading = true;
      updatePlayerUI();
      updateMediaSession();
    }
    return true;
  }
  if (!playNow && historyNext && historyNext.length) return true;
  if (!currentTrack()) return false;
  historyLoading = true;
  historyQueueRef = p.queue;
  if (playNow) {
    historyPlayNow = true;
    p.playing = false;
    p.loading = true;
    updatePlayerUI();
    updateMediaSession();
  }
  const epoch = historyEpoch;
  const queueRef = p.queue;
  const finishEmpty = () => {
    p.loading = false;
    p.playing = false;
    updatePlayerUI();
    const active = currentTrack();
    if (active && canContinueWithHistory()) startRadio(active);
  };
  fetchHistoryQueue().then((tracks) => {
    if (epoch !== historyEpoch || p.queue !== queueRef) return;
    historyLoading = false;
    const shouldPlay = historyPlayNow;
    historyPlayNow = false;
    if (shouldPlay) {
      if (!startHistoryQueue(tracks)) finishEmpty();
    } else {
      historyNext = tracks.length ? tracks : null;
    }
  }).catch(() => {
    if (epoch !== historyEpoch || p.queue !== queueRef) return;
    historyLoading = false;
    const shouldPlay = historyPlayNow;
    historyPlayNow = false;
    historyNext = null;
    if (shouldPlay) finishEmpty();
  });
  return true;
}

function maybePrefetchHistoryContinuation() {
  if (!p.queue.length || p.repeat !== 'off' || !canContinueWithHistory()) return;
  if (remainingQueueSongs() > 2 || historyNext || historyLoading) return;
  loadHistoryContinuation({ playNow: false });
}

function continueAtQueueEnd(auto = true) {
  if (!canContinueWithHistory()) return false;
  if (historyNext && historyNext.length) {
    return startHistoryQueue(historyNext);
  }
  return loadHistoryContinuation({ playNow: true });
}

// Use the dislike button on the song that is playing. Move to the next song
// that is not disliked, or continue with history when the queue is done.
export function skipDislikedCurrent() {
  const cur = currentTrack();
  if (!cur || !isDisliked(cur.id)) return;
  if (state.jam.active) { if (state.jam.role === 'owner') jamOwnerAction('next'); return; }
  if (sharedDeviceMode() && !state.devices.isOutput) return;
  const [target] = nextIndexFor(true);
  if (target != null) { loadTrack(target, true, { startAt: 0 }); return; }
  if (continueAtQueueEnd(true)) return;
  p.playing = false; p.loading = false; p.currentTime = p.duration || 0;
  updatePlayerUI(); updateMediaSession(); persistStateNow();
}

export function playRadioAt(index = 0) {
  const radio = state.np.radio;
  if (!radio || !radio.tracks || !radio.tracks.length) { startRadio(); return; }
  playQueue(radio.tracks, index, { type: 'radio', id: radio.seedId, title: `Song radio · ${radio.seedTitle}` });
}

// ── Music video dialog ──────────────────────────────────────────────────────
export function openVideo() {
  const cur = currentTrack();
  if (!cur) { toast('Play a song first to open its video.', '', 'video'); return; }
  state.video.wasPlaying = p.playing;
  if (p.playing) audio.pause();
  state.video.open = true;
  const title = $('#video-title');
  if (title) title.textContent = cur.title || 'Music video';
  els.videoFrame.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(cur.id)}?autoplay=1&rel=0&modestbranding=1&playsinline=1`;
  els.videoModal.classList.remove('hidden');
  updateTransportUI();
}

export function closeVideo() {
  if (!state.video.open) return;
  const shouldResume = state.video.wasPlaying;
  state.video.open = false;
  state.video.wasPlaying = false;
  els.videoFrame.src = 'about:blank';
  els.videoModal.classList.add('hidden');
  updateTransportUI();
  if (shouldResume && currentTrack()) {
    if (p.loadedId === currentTrack().id) attemptPlay();
    else loadTrack(p.index, true, { startAt: p.currentTime || 0 });
  }
}

// ── Lyrics auto-scroll pause on manual browse ───────────────────────────────
function pauseLyricsFollow() {
  if (!state.np.open || state.np.tab !== 'lyrics') return;
  if (!state.np.lyrics || !state.np.lyrics.data || !state.np.lyrics.data.hasTimestamps) return;
  if (!state.np.lyricsFollow) return;
  state.np.lyricsFollow = false;
  const button = els.npTabBody ? els.npTabBody.querySelector('.js-lyrics-follow') : null;
  if (button) {
    button.classList.remove('is-active');
    button.setAttribute('aria-pressed', 'false');
    button.title = 'Auto-scroll is off';
    const label = button.querySelector('span');
    if (label) label.textContent = 'Follow off';
  }
}

if (els.npTabBody) {
  els.npTabBody.addEventListener('wheel', pauseLyricsFollow, { passive: true });
  els.npTabBody.addEventListener('touchmove', pauseLyricsFollow, { passive: true });
}

// ── Global persistence hooks ────────────────────────────────────────────────
onOfflineChange(({ kind, id }) => {
  if (kind === 'temp' || kind === 'download') {
    updateQueueCacheUI(id || '');
    if (state.ready) {
      clearTimeout(prefetchRefreshTimer);
      prefetchRefreshTimer = setTimeout(() => { prefetchUpcoming(); }, 80);
    }
  }
});

document.addEventListener('visibilitychange', () => {
  // Never pause when the tab/app is hidden: this is what keeps music playing
  // in the background on Android and iOS. Only save our place.
  if (document.visibilityState === 'hidden' && state.ready) persistStateNow(true);
});

window.addEventListener('pagehide', () => {
  if (!state.ready || !state.account || state.jam.active || mirroringShared()) return;
  clearTimeout(persistTimer);
  persistTimer = null;
  const snap = snapshot();
  saveOfflineSnapshot({ account: state.account, library: state.library, player: snap, home: state.home }).catch(() => {});
  if (state.offline) return;
  try {
    fetch('/api/state', {
      method: 'PUT',
      headers: accountHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(snap),
      keepalive: true,
    }).catch(() => {});
  } catch { /* Page is closing; the next load restores the last saved snapshot. */ }
});

window.setInterval(() => {
  if (state.ready && currentTrack()) persistStateNow();
}, 5000);

// In a jam, the owner's device reports its real audio time. The server stores
// it for the other listeners and does not run its own playback clock.
window.setInterval(() => {
  if (!state.jam.active || state.jam.role !== 'owner' || !state.jam.state) return;
  const cur = currentTrack();
  if (!cur || p.loadedId !== cur.id) return;
  const position = audio.readyState >= 1 ? (Number(audio.currentTime) || 0) : (p.currentTime || 0);
  jamApiFetch(`/api/jams/${encodeURIComponent(state.jam.code)}/sync`, {
    method: 'POST', body: { position, playing: !!(p.playing || p.loading) },
  }).catch(() => {});
}, 1000);

// ── Remote control bridge and shared playback between devices ───────────────
// Every browser reports its player state to the server. Devices signed in to
// the same account share one song. A device plays sound only when it is chosen
// as an output device in the Devices menu.
function remoteSnapshot(extra = {}) {
  const dev = getDeviceIdentity();
  const cur = currentTrack();
  let position = 0;
  let duration = 0;
  if (cur) {
    position = p.loadedId === cur.id ? (Number(audio.currentTime) || p.currentTime || 0) : (p.currentTime || 0);
    if (p.loadedId === cur.id && Number.isFinite(audio.duration) && audio.duration > 0) duration = audio.duration;
    else duration = Number(p.duration) || Number(cur.duration) || 0;
  }
  return {
    title: cur ? (cur.title || '') : '',
    artist: cur ? (cur.artist || '') : '',
    artwork: cur ? (cur.thumbnail || cur.thumbnailUrl || '') : '',
    position: Math.max(0, Number(position) || 0),
    duration: Math.max(0, Number(duration) || 0),
    is_playing: !!cur && !audio.paused && !audio.ended,
    device_id: dev.id,
    device_name: dev.name,
    ready: !!state.devices.sharedReady,
    updated_at: nextClientTime(),
    track: trimmedSharedTrack(cur),
    ...extra,
  };
}

function trimmedSharedTrack(track) {
  if (!track || !track.id) return null;
  const out = {
    id: String(track.id),
    title: track.title || '',
    artist: track.artist || '',
    thumbnail: track.thumbnail || track.thumbnailUrl || '',
    duration: Number(track.duration) || 0,
  };
  if (track.album && track.album.name) out.album = { name: track.album.name };
  return out;
}

function queueSignature() {
  return `${p.index}|${p.shuffle}|${p.repeat}|${p.queue.map((track) => track && track.id).join(',')}`;
}

async function pushRemoteState(forceQueue = false) {
  if (!state.ready || !state.account) return;
  const dev = getDeviceIdentity();
  state.devices.id = dev.id;
  state.devices.name = dev.name;
  const now = Date.now();
  const sig = queueSignature();
  const extra = {};
  if (forceQueue || sig !== lastQueueSig || now - lastQueueSentAt > 10000) {
    extra.queue = p.queue;
    extra.index = p.index;
    extra.order = p.order;
    extra.shuffle = p.shuffle;
    extra.repeat = p.repeat;
    extra.source = p.source;
    lastQueueSig = sig;
    lastQueueSentAt = now;
  }
  try {
    await fetch('/api/remote/state', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify(remoteSnapshot(extra)),
      keepalive: true,
    });
  } catch { /* Remote control is best-effort and must never interrupt playback. */ }
}

function clampSharedPosition(position, duration) {
  const pos = Math.max(0, Number(position) || 0);
  if (duration > 0) return Math.min(pos, Math.max(0, duration - 0.25));
  return pos;
}

function applySharedQueue(data) {
  const tracks = (Array.isArray(data.queue) ? data.queue : []).filter((track) => track && track.id).map((track) => rememberTrack({ ...track }));
  if (!tracks.length) return;
  const n = tracks.length;
  let index = Number.isInteger(data.index) ? data.index : 0;
  if (index < 0 || index >= n) index = 0;
  let order = (Array.isArray(data.order) ? data.order : []).filter((i, pos, arr) => Number.isInteger(i) && i >= 0 && i < n && arr.indexOf(i) === pos);
  if (!order.length) order = tracks.map((_, i) => i);
  for (let i = 0; i < n; i += 1) if (!order.includes(i)) order.push(i);
  if (!order.includes(index)) order.unshift(index);
  p.queue = tracks;
  p.index = index;
  p.order = order;
  p.shuffle = !!data.shuffle;
  p.repeat = ['off', 'all', 'one'].includes(data.repeat) ? data.repeat : 'off';
  if (data.source && typeof data.source === 'object') p.source = data.source;
  state.np.radio = null;
  if (state.np.open && state.np.tab === 'queue') renderNpTab();
  updatePlayerUI();
  updateCurrentRows();
  prefetchUpcoming();
}

function mirrorSharedTrack(track, position, duration, playing) {
  const cur = currentTrack();
  const same = cur && cur.id === track.id;
  if (!audio.paused) audio.pause();
  if (!same) {
    if (audio.getAttribute('src')) { audio.removeAttribute('src'); audio.load(); }
    p.queue = [track];
    p.index = 0;
    p.order = [0];
    p.shuffle = false;
    p.repeat = 'off';
    p.source = { type: 'remote', id: '', title: 'Another device' };
    p.loadedId = null;
    p.loading = false;
    p.pendingSeek = position;
    p.currentTime = position;
    p.duration = duration || Number(track.duration) || 0;
    p.playing = false;
    p.errorRetries = 0;
    state.np.radio = null;
    state.np.lyrics = null;
    state.np.lyricIndex = -1;
    updatePlayerUI();
    updateCurrentRows();
    if (state.np.open) {
      if (state.np.tab === 'lyrics') loadLyrics(track.id);
      else renderNpTab();
    }
  } else {
    if (duration > 0) p.duration = duration;
    p.currentTime = position;
    p.position = position;
    p.queue[0] = track;
    updateProgressUI();
    updateTransportUI();
    highlightLyrics();
  }
}

function syncOutputToShared(track, position, duration, playing, force) {
  if (state.jam.active) return;
  if (pendingLocalTrackId) {
    if (track.id === pendingLocalTrackId) {
      pendingLocalTrackId = '';
    } else if (isFreshLocalSelection()) {
      // The server has not stored the song this device just picked yet.
      pushRemoteState();
      return;
    } else {
      pendingLocalTrackId = '';
    }
  }
  const cur = currentTrack();
  const durationTarget = duration || Number(track.duration) || 0;
  if (!cur || cur.id !== track.id) {
    const index = p.queue.findIndex((item) => item && item.id === track.id);
    if (index < 0) {
      p.queue = [track];
      p.index = 0;
      p.order = [0];
    } else {
      p.index = index;
      if (!p.order.includes(index)) p.order.push(index);
    }
    startAudio(p.index, position, false, playing, false);
    p.duration = durationTarget || p.duration;
    updateProgressUI();
    return;
  }
  if (p.loadedId !== track.id) {
    startAudio(p.index, position, false, playing, false);
    return;
  }
  p.duration = durationTarget || p.duration;
  const ignore = !force && Date.now() < lastLocalChangeAt + 900;
  if (!ignore) {
    const targetPlaying = playing && !state.video.open;
    if (targetPlaying && audio.paused && !audio.ended) {
      const drift = Math.abs((audio.currentTime || 0) - position);
      if (drift > 2 || force) {
        try { audio.currentTime = clampSharedPosition(position, durationTarget); } catch { p.pendingSeek = position; }
      }
      p.currentTime = position;
      attemptPlay(true);
    } else if (!playing && !audio.paused) {
      audio.pause();
    } else if (!audio.paused) {
      const drift = Math.abs((audio.currentTime || 0) - position);
      if (drift > 2.0) {
        try { audio.currentTime = clampSharedPosition(position, durationTarget); } catch { /* ignore */ }
        p.currentTime = position;
      }
    } else {
      const current = Number(audio.currentTime) || 0;
      if (force || Math.abs(current - position) > 1.0) {
        try { audio.currentTime = clampSharedPosition(position, durationTarget); } catch { /* ignore */ }
        p.currentTime = position;
      }
    }
  }
  updateProgressUI();
  updateTransportUI();
}

function applySharedEnvelope(data, { skipPlayback = false, deferPush = false } = {}) {
  if (!data || typeof data !== 'object') return false;
  const dev = state.devices;
  const wasOutput = dev.isOutput;
  dev.list = Array.isArray(data.devices) ? data.devices : [];
  dev.outputs = Array.isArray(data.outputs) ? data.outputs : [];
  const isOutput = data.is_output === true || dev.outputs.includes(dev.id);
  const becameOutput = isOutput && !dev.isOutput;
  dev.isOutput = isOutput;
  dev.sharedActive = data.active === true;
  dev.sharedPlaying = dev.sharedActive && data.is_playing === true;
  updateDeviceIndicators();
  if (!isOutput && wasOutput) {
    // Another device took over. Drop any pending takeover of our own so this
    // device stays silent until it presses a control again.
    pendingLocalTrackId = '';
    localSelectionAt = 0;
  }
  if (skipPlayback) return becameOutput;
  if (!sharedDeviceMode()) return becameOutput;
  if (!dev.sharedActive || !data.track || !data.track.id) {
    if (isOutput) {
      const wasReady = dev.sharedReady;
      dev.sharedReady = true;
      if (!wasReady && !deferPush) pushRemoteState(true);
    }
    return becameOutput;
  }
  const track = rememberTrack(data.track);
  const position = Math.max(0, Number(data.position) || 0);
  const duration = Math.max(0, Number(data.duration) || Number(track.duration) || 0);
  const playing = data.is_playing === true;
  if (!isOutput) {
    dev.sharedReady = false;
    if (isFreshLocalSelection()) {
      // This device just chose a song. Keep it instead of mirroring an old song.
      window.setTimeout(() => { becomeOutput({ skipPlayback: true }); }, 250);
    } else {
      mirrorSharedTrack(track, position, duration, playing);
    }
    return becameOutput;
  }
  if (becameOutput) dev.sharedReady = false;
  if (!dev.sharedReady) {
    if (isFreshLocalSelection()) {
      // A song picked on this device wins over an older shared song.
      dev.sharedReady = true;
      if (!deferPush) pushRemoteState(true);
    } else {
      if (Array.isArray(data.queue) && data.queue.length) applySharedQueue(data);
      syncOutputToShared(track, position, duration, playing, true);
      dev.sharedReady = true;
      if (!deferPush) pushRemoteState(true);
    }
  } else if (data.controller && data.controller === dev.id) {
    // This device sets the shared playback time. Do not seek it to its own echo.
    dev.sharedPlaying = dev.sharedActive && data.is_playing === true;
    updateDeviceIndicators();
    return becameOutput;
  } else {
    syncOutputToShared(track, position, duration, playing, false);
  }
  return becameOutput;
}

async function becomeOutput({ skipPlayback = false, deferPush = false } = {}) {
  const dev = getDeviceIdentity();
  const post = () => fetch('/api/remote/outputs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify({ device_ids: [dev.id], device_id: dev.id }),
  });
  try {
    let response = await post();
    if (!response.ok) {
      // Make sure the server knows this device, then try once more.
      await pushRemoteState(true);
      response = await post();
    }
    if (!response.ok) return false;
    const data = await response.json().catch(() => null);
    if (!data) return false;
    applySharedEnvelope(data, { skipPlayback, deferPush });
    state.devices.isOutput = true;
    state.devices.sharedReady = true;
    updateDeviceIndicators();
    return true;
  } catch { return false; }
}

async function syncSharedOnce() {
  if (!state.ready || !state.account) return;
  const accountKey = state.account.id || state.account.name || '';
  if (accountKey !== sharedAccountId) {
    sharedAccountId = accountKey;
    state.devices.sharedReady = false;
    state.devices.isOutput = false;
    state.devices.list = [];
    state.devices.outputs = [];
    state.devices.sharedActive = false;
    state.devices.sharedPlaying = false;
    lastQueueSig = '';
    lastQueueSentAt = 0;
  }
  const dev = getDeviceIdentity();
  state.devices.id = dev.id;
  state.devices.name = dev.name;
  try {
    const response = await fetch(`/api/remote/connect?device_id=${encodeURIComponent(dev.id)}`, { credentials: 'same-origin', cache: 'no-store' });
    if (!response.ok) return;
    const data = await response.json().catch(() => null);
    if (data && state.ready && state.account) applySharedEnvelope(data);
  } catch { /* Server may be restarting; try again on the next tick. */ }
}

function updateDeviceIndicators() {
  $$('.js-devices').forEach((button) => {
    button.classList.toggle('is-active', state.devices.list.length > 1 && state.devices.isOutput);
  });
  if (els.modalRoot && !els.modalRoot.classList.contains('hidden') && els.modalRoot.querySelector('.devices-modal')) {
    const sig = state.devices.list.map((device) => `${device.id}:${device.name}:${device.output}:${device.is_this}`).join('|');
    if (sig !== lastDeviceModalSig) renderDevicesModal();
  }
}

function renderDevicesModal() {
  const dev = state.devices;
  const rows = dev.list.map((device) => {
    const output = dev.outputs.includes(device.id);
    const isThis = device.id === dev.id || device.is_this === true;
    const phone = /phone|iphone|android|ipad|tablet/i.test(device.name || '');
    const sub = output ? 'Sound plays on this device' : 'Silent';
    return `<button class="device-row${output ? ' is-output' : ''}" type="button" data-action="toggle-output" data-device-id="${esc(device.id)}" aria-pressed="${output}">
      <span class="device-icon">${icon(phone ? 'note' : 'disc')}</span>
      <span class="device-text"><span class="device-name">${esc(device.name || 'Device')}${isThis ? ' <small>(this device)</small>' : ''}</span><span class="device-sub">${sub}</span></span>
      <span class="device-state">${icon('check')}</span>
    </button>`;
  }).join('');
  const list = rows || '<p class="modal-note">No signed-in devices found yet. Open Musify on your phone or another browser and sign in to the same account.</p>';
  openModal(`<div class="modal-card devices-modal">
    <div class="modal-head"><div><span class="eyebrow">Playback</span><h3>Devices</h3></div><button class="icon-btn" data-action="close-modal" aria-label="Close">${icon('close')}</button></div>
    <div class="modal-body"><div class="device-list">${list}</div><p class="modal-note">Tap a device to turn its sound on or off. You can choose more than one device, or none. All signed-in devices show the same song.</p></div>
    <div class="modal-foot"><button class="pill-btn" type="button" data-action="close-modal">Done</button></div>
  </div>`);
  lastDeviceModalSig = dev.list.map((device) => `${device.id}:${device.name}:${device.output}:${device.is_this}`).join('|');
}

export async function openDevices() {
  const dev = getDeviceIdentity();
  state.devices.id = dev.id;
  state.devices.name = dev.name;
  try {
    const response = await fetch(`/api/remote/connect?device_id=${encodeURIComponent(dev.id)}`, { credentials: 'same-origin', cache: 'no-store' });
    if (response.ok) {
      const data = await response.json().catch(() => null);
      if (data) applySharedEnvelope(data);
    }
  } catch { /* Show the list we already have. */ }
  renderDevicesModal();
}

export async function toggleOutputDevice(deviceId) {
  if (!deviceId) return;
  const dev = state.devices;
  const currently = dev.outputs.includes(deviceId);
  const nextOutputs = currently ? dev.outputs.filter((id) => id !== deviceId) : [...new Set([...dev.outputs, deviceId])];
  try {
    const response = await fetch('/api/remote/outputs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ device_ids: nextOutputs, device_id: getDeviceIdentity().id }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      toast((data && data.error) || 'Could not change devices.', 'error');
      return;
    }
    applySharedEnvelope(data);
    renderDevicesModal();
  } catch {
    toast('Could not reach the Musify server.', 'error');
  }
}

function runRemoteAction(action, position) {
  if (action === 'sync') { syncSharedOnce(); return; }
  if (action === 'previous') prevTrack();
  else if (action === 'next') nextTrack();
  else if (action === 'toggle') togglePlay();
  else if (action === 'play') { if (!p.playing) togglePlay(); }
  else if (action === 'pause') { if (p.playing) audio.pause(); }
  else if (action === 'seek') seekTo(Number(position) || 0);
  else return;
  window.setTimeout(() => pushRemoteState(), 120);
  window.setTimeout(() => pushRemoteState(), 600);
}

let remoteBridgeStarted = false;
export function startRemoteBridge() {
  if (remoteBridgeStarted) return;
  remoteBridgeStarted = true;
  const dev = getDeviceIdentity();
  state.devices.id = dev.id;
  state.devices.name = dev.name;
  window.setInterval(() => pushRemoteState(), 750);
  pushRemoteState(true);
  window.setInterval(syncSharedOnce, DEVICE_POLL_MS);
  syncSharedOnce();
  const poll = async () => {
    if (state.ready && state.account) {
      try {
        const response = await fetch('/api/remote/events', { credentials: 'same-origin', cache: 'no-store' });
        if (response.status === 401) return;
        if (response.ok) {
          const data = await response.json().catch(() => null);
          if (data && data.action) runRemoteAction(data.action, data.position);
        }
      } catch { /* Server may be restarting; try again below. */ }
    }
    window.setTimeout(poll, 300);
  };
  poll();
}

setupMediaSession();
updatePlayerUI();
