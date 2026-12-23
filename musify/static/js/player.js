// Playback engine: audio element, queue rules, persistence, now-playing,
// lyrics, radio and the music-video switch. Mirrors musify/player.py.

import {
  $, $$, els, state, icon, setUse, esc, fmtTime, plural, currentTrack, rememberTrack, refreshLikeUI,
  refreshDownloadUI, accountHeaders, apiFetch, toast, navigate, typeLabel, artContents,
} from './core.js';

const audio = els.audio;
const p = state.player;
let persistTimer = null;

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
  if (auto && p.repeat === 'one') return [p.index, true];
  const pos = p.order.indexOf(p.index);
  if (pos >= 0 && pos + 1 < p.order.length) return [p.order[pos + 1], false];
  if (p.repeat === 'all' && p.order.length) return [p.order[0], false];
  return [null, false];
}

export function restorePlayer(saved) {
  // Always stop the previous audio first (profile switch and first boot).
  clearTimeout(persistTimer);
  persistTimer = null;
  try { audio.pause(); } catch { /* not loaded yet */ }
  audio.removeAttribute('src');
  audio.load();
  els.app.classList.remove('is-playing');
  state.np.lyrics = null;
  state.np.lyricIndex = -1;
  state.np.radio = null;
  state.np.radioLoading = false;
  if (!saved || typeof saved !== 'object') {
    p.queue = []; p.index = -1; p.order = []; p.shuffle = false; p.repeat = 'off';
    p.source = null; p.currentTime = 0; p.position = 0; p.duration = 0;
    p.loadedId = null; p.playing = false; p.loading = false; p.pendingSeek = 0; p.errorRetries = 0;
    updatePlayerUI();
    updateCurrentRows();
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
  refreshDownloadUI();
}

// ── Persistence ─────────────────────────────────────────────────────────────
function snapshot() {
  const cur = currentTrack();
  const position = cur ? (p.loadedId === cur.id ? (audio.currentTime || p.currentTime || 0) : (p.currentTime || 0)) : 0;
  return {
    tracks: p.queue, index: p.index, order: p.order, shuffle: p.shuffle, repeat: p.repeat,
    source: p.source, position, volume: p.volume,
  };
}

export async function persistStateNow(keepalive = false) {
  if (!state.ready) return;
  clearTimeout(persistTimer);
  persistTimer = null;
  try {
    await fetch('/api/state', {
      method: 'PUT', headers: accountHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify(snapshot()), keepalive,
    });
  } catch { /* Persistence is best-effort and must never interrupt playback. */ }
}

export function persistStateSoon() {
  if (!state.ready) return;
  clearTimeout(persistTimer);
  persistTimer = setTimeout(() => persistStateNow(), 700);
}

// ── Audio loading and events ────────────────────────────────────────────────
function attemptPlay() {
  const result = audio.play();
  if (!result || typeof result.catch !== 'function') return;
  result.catch((error) => {
    if (error && error.name === 'AbortError') return;
    p.playing = false;
    p.loading = false;
    updatePlayerUI();
    if (error && error.name === 'NotAllowedError') toast('Tap play to start listening.', '', 'play');
    else toast('Playback could not start. Tap play to try again.', 'error');
  });
}

function startAudio(index, startAt = 0, isRetry = false, autoplay = true) {
  if (index < 0 || index >= p.queue.length) return;
  p.index = index;
  const track = rememberTrack(p.queue[index]);
  if (!p.order.includes(index)) p.order.push(index);
  p.errorRetries = isRetry ? p.errorRetries : 0;
  p.loadedId = track.id;
  p.duration = Number(track.duration) || 0;
  p.currentTime = Math.max(0, Number(startAt) || 0);
  p.pendingSeek = autoplay ? p.currentTime : 0;
  p.playing = false;
  p.loading = autoplay;
  p.source = p.source || { type: 'track', id: track.id, title: track.title };
  if (p.source.type !== 'radio') state.np.radio = null;
  p.lyrics = null;
  state.np.lyrics = null;
  state.np.lyricIndex = -1;
  audio.pause();
  const params = new URLSearchParams();
  const accountId = state.account && state.account.id;
  if (accountId) params.set('account', accountId);
  if (isRetry) params.set('retry', String(p.errorRetries));
  const suffix = params.toString();
  audio.src = `/api/stream/${encodeURIComponent(track.id)}${suffix ? `?${suffix}` : ''}`;
  audio.load();
  if (autoplay) attemptPlay();
  updatePlayerUI();
  updateCurrentRows();
  if (autoplay && !isRetry) recordRecent(track);
  if (state.np.open) {
    if (state.np.tab === 'lyrics') loadLyrics(track.id);
    else renderNpTab();
  }
  persistStateSoon();
}

export function loadTrack(index, autoplay = true, { startAt = 0 } = {}) {
  startAudio(index, startAt, false, autoplay);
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
});

audio.addEventListener('pause', () => {
  p.playing = false;
  p.loading = false;
  els.app.classList.remove('is-playing');
  updatePlayerUI();
  updateMediaSession();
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
  if (p.loadedId && Number.isFinite(audio.currentTime)) p.currentTime = audio.currentTime;
  updateProgressUI();
  highlightLyrics();
});

audio.addEventListener('ended', () => {
  const [target, replay] = nextIndexFor(true);
  if (replay) {
    if (p.loadedId !== currentTrack()?.id) loadTrack(p.index, true, { startAt: 0 });
    else { audio.currentTime = 0; attemptPlay(); }
    return;
  }
  if (target == null) {
    p.playing = false;
    p.currentTime = p.duration || 0;
    updatePlayerUI();
    updateMediaSession();
    persistStateNow();
    return;
  }
  loadTrack(target, true);
});

audio.addEventListener('error', () => {
  const cur = currentTrack();
  if (!cur || p.loadedId !== cur.id || !audio.getAttribute('src')) return;
  if (state.video.open) return;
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

// ── Transport ───────────────────────────────────────────────────────────────
export function togglePlay() {
  const cur = currentTrack();
  if (p.playing) { audio.pause(); return; }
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

export function nextTrack(auto = false) {
  const cur = currentTrack();
  if (!cur) return false;
  const [target, replay] = nextIndexFor(auto);
  if (replay) {
    if (p.loadedId !== cur.id) loadTrack(p.index, true, { startAt: 0 });
    else { audio.currentTime = 0; attemptPlay(); }
    return true;
  }
  if (target == null) {
    if (!auto) toast('End of queue.', '', 'queue');
    else { p.playing = false; p.currentTime = p.duration || 0; updatePlayerUI(); }
    persistStateNow();
    return false;
  }
  loadTrack(target, true, { startAt: 0 });
  return true;
}

export function prevTrack() {
  const cur = currentTrack();
  if (!cur) return;
  if ((p.loadedId === cur.id ? audio.currentTime : p.currentTime) > 3.5) { seekTo(0); return; }
  const pos = p.order.indexOf(p.index);
  let target = p.index;
  if (pos > 0) target = p.order[pos - 1];
  else if (p.repeat === 'all' && p.order.length) target = p.order[p.order.length - 1];
  if (target !== p.index) loadTrack(target, true, { startAt: 0 });
  else if (p.loadedId !== cur.id) loadTrack(p.index, true, { startAt: 0 });
  else seekTo(0);
}

export function toggleShuffle() {
  p.shuffle = !p.shuffle;
  buildOrder();
  updatePlayerUI();
  persistStateSoon();
  if (state.np.open && state.np.tab === 'queue') renderNpTab();
  toast(p.shuffle ? 'Shuffle on' : 'Shuffle off', '', 'shuffle', 1500);
}

export function cycleRepeat() {
  p.repeat = { off: 'all', all: 'one', one: 'off' }[p.repeat] || 'off';
  updatePlayerUI();
  persistStateSoon();
  toast(p.repeat === 'off' ? 'Repeat off' : p.repeat === 'all' ? 'Repeat queue' : 'Repeat one song', '', 'repeat', 1500);
}

export function seekTo(seconds) {
  const cur = currentTrack();
  if (!cur) return;
  let target = Math.max(0, Number(seconds) || 0);
  const duration = Number.isFinite(p.duration) && p.duration > 0 ? p.duration : 0;
  if (duration && target > duration) target = Math.max(0, duration - 0.05);
  if (p.loadedId !== cur.id) {
    loadTrack(p.index, true, { startAt: target });
    return;
  }
  try { audio.currentTime = target; } catch { /* ignore */ }
  p.currentTime = target;
  updateProgressUI();
  highlightLyrics();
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
export function playQueue(tracks, startIndex = 0, source = null, { shuffle = null, autoplay = true } = {}) {
  const clean = (tracks || []).filter((track) => track && track.id).map(rememberTrack);
  if (!clean.length) { toast('No playable songs here.'); return false; }
  if (shuffle === true) p.shuffle = true;
  if (shuffle === false) p.shuffle = false;
  const start = Math.max(0, Math.min(clean.length - 1, Number(startIndex) || 0));
  p.queue = clean;
  p.index = start;
  p.source = source || { type: 'collection', id: '', title: 'Queue' };
  p.source = { type: p.source.type || 'collection', id: p.source.id || '', title: p.source.title || 'Queue' };
  if (p.source.type !== 'radio') state.np.radio = null;
  buildOrder();
  startAudio(p.index, 0, false, autoplay);
  return true;
}

export function playAtIndex(index) {
  if (!(index >= 0 && index < p.queue.length)) return;
  if (state.video.open) closeVideo();
  startAudio(index, 0, false, true);
  if (state.np.open && state.np.tab !== 'lyrics') renderNpTab();
}

export function addToQueue(track, nextUp = false) {
  if (!track || !track.id) return;
  rememberTrack(track);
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

export function removeQueueIndex(index) {
  if (!(index >= 0 && index < p.queue.length)) return;
  const wasCurrent = index === p.index;
  const wasPlaying = p.playing;
  p.queue.splice(index, 1);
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

export function clearQueue() {
  p.queue = []; p.index = -1; p.order = []; p.source = null; p.loadedId = null;
  p.playing = false; p.loading = false; p.currentTime = 0; p.duration = 0;
  state.np.radio = null;
  audio.pause(); audio.removeAttribute('src'); audio.load();
  updatePlayerUI(); refreshLikeUI(); updateCurrentRows(); updateNp(); renderNpTab(); persistStateNow();
  toast('Queue cleared', '', 'trash', 1500);
}

export function moveQueue(fromIndex, toIndex) {
  if (p.shuffle) return false;
  if (!(fromIndex >= 0 && fromIndex < p.queue.length && toIndex >= 0 && toIndex < p.queue.length) || fromIndex === toIndex) return false;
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
  for (const button of $$('.js-play')) {
    setUse(button, p.playing ? 'pause' : 'play');
    button.title = p.playing ? 'Pause' : 'Play';
    button.setAttribute('aria-label', p.playing ? 'Pause' : 'Play');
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
  els.app.classList.toggle('is-playing', p.playing);
  document.title = cur ? `${cur.title} • ${cur.artist || 'Musify'} • Musify` : 'Musify';
  refreshDownloadUI();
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
  safe('play', () => { if (currentTrack() && !p.playing) togglePlay(); });
  safe('pause', () => { if (p.playing) audio.pause(); });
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

export async function loadLyrics(id, force = false) {
  if (!id) return;
  const existing = state.np.lyrics;
  if (!force && existing && existing.id === id && (existing.loading || existing.data || existing.error)) {
    if (state.np.open && state.np.tab === 'lyrics') renderNpTab();
    return;
  }
  const seq = ++state.np.lyricsSeq;
  state.np.lyrics = { id, loading: true, data: null, error: null };
  state.np.lyricIndex = -1;
  if (state.np.open && state.np.tab === 'lyrics') renderNpTab();
  try {
    const data = await apiFetch(`/api/lyrics/${encodeURIComponent(id)}`);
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

function highlightLyrics() {
  if (!state.np.open || state.np.tab !== 'lyrics') return;
  const lyrics = state.np.lyrics;
  if (!lyrics || !lyrics.data || !lyrics.data.hasTimestamps) return;
  const lines = lyrics.data.lines || [];
  const ms = (currentTrack() && p.loadedId === currentTrack().id ? p.currentTime : 0) * 1000;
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
  if (index >= 0 && nodes[index]) {
    try { nodes[index].scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch { /* ignore */ }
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
  return `<div class="queue-row${entry.current ? ' current' : ''}" data-index="${entry.index}" data-action="queue-play"${draggable ? ' draggable="true"' : ''}>
    ${handle}
    <span class="q-index">${entry.current ? icon('volume') : position}</span>
    <span class="track-art art-wrap">${artContents(track)}</span>
    <span class="q-text"><span class="q-title">${esc(track.title || 'Untitled')}</span><span class="q-sub">${esc(track.artist || '')}${track.album?.name ? ` · ${esc(track.album.name)}` : ''}</span></span>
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
  if (!lines.length) return '<div class="lyrics-message">YouTube Music has no lyrics for this song yet.</div>';
  const body = lines.map((line, i) => {
    const text = line.text ? esc(line.text) : '&nbsp;';
    const start = line.start === null || line.start === undefined ? '' : line.start;
    const clickable = start !== '' ? ` data-action="lyrics-seek" data-start="${Number(start) || 0}"` : '';
    const placeholder = start === '' ? ' placeholder' : '';
    return `<p class="lyrics-line${placeholder}" data-index="${i}"${clickable}>${text}</p>`;
  }).join('');
  return `<div class="lyrics-box">${body}</div><div class="lyrics-source">${esc(data.source || 'Lyrics from YouTube Music')}${data.hasTimestamps ? ' · Synced' : ''}</div>`;
}

function queueHTML() {
  const entries = queueEntries();
  const upcomingCount = Math.max(0, entries.length - 1);
  if (!entries.length) {
    return `<div class="lyrics-message">The queue is empty. Play a song, an album or a playlist and it will show up here.</div>`;
  }
  const rows = entries.map((entry, pos) => queueRowHTML(entry, pos + 1)).join('');
  return `<div class="np-queue-head">
      <div><strong>Queue</strong> · ${plural(upcomingCount, 'song').replace('songs', 'up next').replace('song', 'up next')}</div>
      <div class="np-queue-actions">
        <button class="pill-btn" type="button" data-action="start-radio">${icon('radio')}<span>Song radio</span></button>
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
    const tracks = (data.tracks || []).filter((track) => track && track.id).map(rememberTrack);
    if (!tracks.length) { toast('YouTube Music could not build a radio for this song.', '', 'radio'); return; }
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

// ── Global persistence hooks ────────────────────────────────────────────────
document.addEventListener('visibilitychange', () => {
  // Never pause when the tab/app is hidden: this is what keeps music playing
  // in the background on Android and iOS. Only save our place.
  if (document.visibilityState === 'hidden' && state.ready) persistStateNow(true);
});

window.addEventListener('pagehide', () => {
  if (!state.ready || !state.account) return;
  clearTimeout(persistTimer);
  persistTimer = null;
  try {
    fetch('/api/state', {
      method: 'PUT',
      headers: accountHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(snapshot()),
      keepalive: true,
    }).catch(() => {});
  } catch { /* Page is closing; the next load restores the last saved snapshot. */ }
});

window.setInterval(() => {
  if (state.ready && currentTrack()) persistStateNow();
}, 5000);

setupMediaSession();
updatePlayerUI();
