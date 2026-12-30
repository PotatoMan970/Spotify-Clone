// App entry: boot, routing, event delegation, keyboard shortcuts, quick search
// and drag-to-reorder for the queue.

import {
  $, $$, els, state, icon, esc, fmtTime, apiFetch, toast, setLibrary, parseRoute, currentTrack,
  trackForId, findLocalPlaylist, closeMenu, activateMenuItem, closeModal, openProfileModal, openRenameAccountModal,
  onLibraryChange, refreshAccountUI, openConfirm, showAuthGate, hideAuthGate,
  rememberItem, artContents, subtitleFor, typeLabel, hrefFor, navigate, saveRecentSearch,
  emptyStateHTML, refreshLikeUI, contexts, entityCache, detailCache, trackCache,
  renderSidebar, saveLibrarySort, resumeLibraryOps, startLibrarySync, stopLibrarySync, syncLibraryNow,
} from './core.js';
import {
  restorePlayer, persistStateNow, togglePlay, nextTrack, prevTrack, toggleShuffle, cycleRepeat, seekTo, seekBy, startRemoteBridge, openDevices, toggleOutputDevice,
  setVolume, toggleMute, removeQueueIndex, clearQueue, moveQueue, openNp, closeNp, setNpTab,
  openVideo, closeVideo, startRadio, playRadioAt, playQueue, playAtIndex, updateCurrentRows,
  changeLyricOffset, toggleLyricsFollow, seekToLyric, cacheTrackById, capturePlayerSnapshot,
} from './player.js';
import {
  initOffline, saveOfflineSnapshot, loadOfflineSnapshot, ensurePersistentStorage, resetOffline,
  downloadedTracks, retryDownload, cancelDownload, clearDownloads,
} from './offline.js';
import { renderJamPage, hostJam, joinJam, leaveJam, endJam, kickJamMember, restoreSavedJam } from './jam.js';
import {
  renderHome, renderSearch, renderSearchIdle, runSearch, submitSearch, pickSuggestion, updateSearchUrl,
  fetchSuggestions, renderAlbum, renderRemotePlaylist, renderLocalPlaylist, renderLiked,
  renderArtist, renderBrowse, renderLibrary, renderLibraryResults, handleRowPlay, toggleLikeById,
  toggleLikeCurrent, toggleDislikeById, toggleDislikeCurrent, toggleSaveAlbumById, toggleFollowArtistById, playCard, openTrackMenu, openAddToPlaylist,
  addTrackToPlaylist, openPlaylistEditor, savePlaylistForm, openPlaylistMenu, confirmDeletePlaylist,
  openSavedItemMenu, applyDetailFind, renderDownloads, startCollectionDownload, cancelCollectionDownload,
  queueTrackDownload, confirmRemoveDownload, reorderPlaylistTrack,
} from './pages.js';

// ── Navigation chrome ───────────────────────────────────────────────────────
function updateNav(route) {
  let top = 'library';
  if (route.name === 'home') top = 'home';
  else if (route.name === 'search' || route.name === 'browse') top = 'search';
  else if (route.name === 'jam') top = 'jam';
  else if (route.name === 'downloads') top = 'downloads';
  $$('.side-nav .side-link').forEach((el) => el.classList.toggle('active', el.dataset.nav === top));
  const mobile = route.name === 'home' ? 'home' : (route.name === 'search' || route.name === 'browse') ? 'search' : route.name === 'jam' ? 'jam' : route.name === 'downloads' ? 'downloads' : 'library';
  $$('.mobile-nav a').forEach((el) => el.classList.toggle('active', el.dataset.nav === mobile));
  $$('.liked-link').forEach((el) => el.classList.toggle('active', route.name === 'liked'));
  $$('.side-playlist').forEach((el) => el.classList.toggle('active', route.name === 'local' && el.dataset.nav === `local:${route.id}`));
}

function hideSearchSuggest() {
  const pop = $('#suggest-pop');
  if (pop) { pop.classList.add('hidden'); pop.innerHTML = ''; }
  state.search.suggestions = [];
}

function clearTimers() {
  clearTimeout(state.search.timer);
  clearTimeout(state.search.suggestTimer);
  clearTimeout(state.libraryUI.timer);
  clearTimeout(state.quick.timer);
}

async function renderRoute() {
  const route = parseRoute();
  state.route = route;
  closeMenu();
  hideSearchSuggest();
  clearTimers();
  state.search.seq += 1;
  state.search.suggestSeq += 1;
  state.libraryUI.seq += 1;
  updateNav(route);
  const token = ++state.renderToken;
  if (els.main) els.main.scrollTop = 0;
  switch (route.name) {
    case 'home': await renderHome(token); break;
    case 'search': await renderSearch(token, route); break;
    case 'library': renderLibrary(token, { reset: true }); break;
    case 'liked': renderLiked(token); break;
    case 'jam': renderJamPage(token, { force: true }); break;
    case 'downloads': await renderDownloads(token); break;
    case 'local': await renderLocalPlaylist(token, route.id); break;
    case 'playlist': await renderRemotePlaylist(token, route.id); break;
    case 'album': await renderAlbum(token, route.id); break;
    case 'artist': await renderArtist(token, route.id); break;
    case 'browse': await renderBrowse(token, route); break;
    default: await renderHome(token);
  }
}

// ── Search input behaviour ──────────────────────────────────────────────────
function handleSearchInput(value) {
  if (state.route.name !== 'search') return;
  const clearButton = $('.search-form [data-action="clear-search"]');
  if (clearButton) clearButton.hidden = !value;
  clearTimeout(state.search.timer);
  clearTimeout(state.search.suggestTimer);
  const query = value.trim();
  if (!query) {
    state.search.query = '';
    state.search.filter = 'all';
    state.search.results = null;
    state.search.loading = false;
    state.search.seq += 1;
    state.search.suggestSeq += 1;
    updateSearchUrl('', 'all');
    hideSearchSuggest();
    renderSearchIdle();
    return;
  }
  state.search.suggestTimer = setTimeout(() => {
    if (state.route.name === 'search') fetchSuggestions(query);
  }, 160);
  state.search.timer = setTimeout(() => {
    if (state.route.name !== 'search') return;
    const input = $('#search-input');
    if (!input || input.value.trim() !== query) return;
    updateSearchUrl(query, state.search.filter);
    runSearch(query, state.search.filter);
  }, 380);
}

function handleLibrarySearch(value) {
  state.libraryUI.query = value;
  clearTimeout(state.libraryUI.timer);
  state.libraryUI.timer = setTimeout(() => {
    if (state.route.name === 'library') renderLibraryResults();
  }, 200);
}

// ── Quick search (Ctrl+K) ───────────────────────────────────────────────────
function openQuickSearch() {
  if (!state.ready) return;
  els.quickRoot.classList.remove('hidden');
  const input = $('#quick-input');
  const results = $('#quick-results');
  state.quick.seq += 1;
  state.quick.items = [];
  state.quick.active = -1;
  state.quick.timer = null;
  if (input) input.value = '';
  if (results) results.innerHTML = '<div class="quick-empty">Type a song, artist, album or playlist. Press <kbd>Enter</kbd> for the full search page.</div>';
  setTimeout(() => { if (input) { try { input.focus(); } catch { /* ignore */ } } }, 20);
}

function closeQuickSearch() {
  els.quickRoot.classList.add('hidden');
  clearTimeout(state.quick.timer);
  state.quick.seq += 1;
  state.quick.items = [];
  state.quick.active = -1;
  const input = $('#quick-input');
  if (input) input.blur();
}

async function runQuickSearch(query) {
  const seq = ++state.quick.seq;
  const input = $('#quick-input');
  if (!input || input.value.trim() !== query) return;
  try {
    const data = await apiFetch(`/api/search?q=${encodeURIComponent(query)}&filter=all`);
    if (seq !== state.quick.seq || els.quickRoot.classList.contains('hidden')) return;
    const items = [];
    const seen = new Set();
    const add = (item) => {
      if (!item || !item.id) return;
      const key = `${item.type}|${item.id}`;
      if (seen.has(key)) return;
      seen.add(key);
      rememberItem(item);
      items.push(item);
    };
    add(data.top);
    (data.songs || []).slice(0, 3).forEach(add);
    (data.artists || []).slice(0, 2).forEach(add);
    (data.albums || []).slice(0, 2).forEach(add);
    (data.playlists || []).slice(0, 2).forEach(add);
    (data.videos || []).slice(0, 1).forEach(add);
    state.quick.items = items;
    state.quick.active = -1;
    const results = $('#quick-results');
    if (!results) return;
    if (!items.length) {
      results.innerHTML = `<div class="quick-empty">No results for "${esc(query)}". Press <kbd>Enter</kbd> to search on the full page.</div>`;
      return;
    }
    results.innerHTML = items.map((item, i) => `<button class="quick-row${item.type === 'artist' ? ' is-artist' : ''}" type="button" data-action="quick-open" data-index="${i}">
      <span class="q-art art-wrap">${artContents(item)}</span>
      <span class="q-text"><span class="q-title">${esc(item.title || item.name || 'Untitled')}</span><span class="q-sub">${esc(subtitleFor(item))}</span></span>
      <span class="q-kind">${esc(typeLabel(item.type))}</span>
    </button>`).join('');
  } catch (error) {
    if (seq !== state.quick.seq) return;
    const results = $('#quick-results');
    if (results) results.innerHTML = `<div class="quick-empty">${esc(error.message || 'Search failed.')}</div>`;
  }
}

function handleQuickInput(value) {
  clearTimeout(state.quick.timer);
  const query = value.trim();
  const results = $('#quick-results');
  if (!results) return;
  if (!query) {
    state.quick.seq += 1;
    state.quick.items = [];
    state.quick.active = -1;
    results.innerHTML = '<div class="quick-empty">Type a song, artist, album or playlist. Press <kbd>Enter</kbd> for the full search page.</div>';
    return;
  }
  results.innerHTML = '<div class="quick-empty">Searching YouTube Music…</div>';
  state.quick.timer = setTimeout(() => runQuickSearch(query), 180);
}

function moveQuickActive(delta) {
  if (!state.quick.items.length) return;
  const rows = $$('.quick-row', $('#quick-results'));
  if (!rows.length) return;
  let next = state.quick.active + delta;
  if (next < -1) next = rows.length - 1;
  if (next >= rows.length) next = -1;
  state.quick.active = next;
  rows.forEach((row, i) => row.classList.toggle('active', i === next));
  if (next >= 0 && rows[next]) rows[next].scrollIntoView({ block: 'nearest' });
}

function openQuickItem(index) {
  const item = state.quick.items[index];
  if (!item) return;
  closeQuickSearch();
  if (item.type === 'track') playCard('track', item.id);
  else {
    const href = hrefFor(item);
    if (href) navigate(href);
  }
}

function submitQuickSearch() {
  const input = $('#quick-input');
  const query = input ? input.value.trim() : '';
  if (!query) return;
  closeQuickSearch();
  state.search.filter = 'all';
  saveRecentSearch(query);
  const target = `#/search?q=${encodeURIComponent(query)}&filter=all`;
  if (location.hash === target) submitSearch(query);
  else location.hash = target;
}

// ── Seeking preview while dragging a slider ─────────────────────────────────
function previewSeek(slider) {
  const value = Number(slider.value) || 0;
  const max = Number(slider.max) || 100;
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  for (const other of $$('.js-seek')) {
    if (other !== slider) other.value = String(value);
    other.style.setProperty('--fill', `${pct}%`);
  }
  for (const el of $$('.js-cur')) el.textContent = fmtTime(value);
  const fill = $('#mobile-progress-fill');
  if (fill) fill.style.width = `${pct}%`;
}

function finishSeek(slider) {
  state.seeking = false;
  const value = Number(slider.value) || 0;
  seekTo(value);
  if (!state.player.playing && currentTrack() && state.player.loadedId !== currentTrack().id) {
    // seekTo already loaded and started the track when it was not loaded yet.
  }
}

// ── Small helpers for actions ───────────────────────────────────────────────
async function copyText(text, successMessage) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      toast(successMessage, '', 'link');
      return;
    }
  } catch { /* fall through to the old clipboard path */ }
  try {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    document.execCommand('copy');
    area.remove();
    toast(successMessage, '', 'link');
  } catch {
    toast('Could not copy the link.', 'error');
  }
}

function trackMenuContext(el) {
  const row = el && typeof el.closest === 'function' ? el.closest('.track-row') : null;
  const playlist = row && row.dataset.playlist ? findLocalPlaylist(row.dataset.playlist) : null;
  const index = row ? Number(row.dataset.index) : NaN;
  return { playlist, index: Number.isInteger(index) ? index : null };
}

function detailContext() {
  const detail = state.detail;
  if (!detail) return null;
  const tracks = detail.tracks || [];
  if (!tracks.length) return null;
  const type = detail.type === 'liked' ? 'liked' : detail.type === 'album' ? 'album' : 'playlist';
  return { tracks, source: { type, id: detail.id, title: detail.title || detail.name || 'Collection' } };
}

function playDetail(shuffle = false) {
  const context = detailContext();
  if (!context) { toast('There are no songs here to play.', '', 'note'); return; }
  const start = shuffle ? Math.floor(Math.random() * context.tracks.length) : 0;
  playQueue(context.tracks, start, context.source, { shuffle });
}

function artistAction(shuffle = false) {
  const detail = state.detail;
  const tracks = (detail && detail.top_tracks) || [];
  if (!tracks.length) { toast('No popular songs are listed for this artist.', '', 'note'); return; }
  const source = { type: 'artist', id: detail.id, title: detail.name || detail.title || 'Artist' };
  const start = shuffle ? Math.floor(Math.random() * tracks.length) : 0;
  playQueue(tracks, start, source, { shuffle });
}

function playLiked() {
  const liked = (state.library && state.library.liked) || [];
  if (!liked.length) { toast('Like a few songs first, then play them here.', '', 'heart'); return; }
  playQueue(liked, 0, { type: 'liked', id: 'liked', title: 'Liked Songs' });
}

// ── Server accounts and sign-in ─────────────────────────────────────────────
let authSubmitting = false;

function clearAccountClientState() {
  stopLibrarySync();
  state.ready = false;
  clearTimers();
  state.search.seq += 1;
  state.search.suggestSeq += 1;
  state.libraryUI.seq += 1;
  state.browseSeq += 1;
  state.renderToken += 1;
  state.np.lyricsSeq += 1;
  state.video.wasPlaying = false;
  closeVideo();
  closeNp();
  contexts.clear();
  entityCache.clear();
  detailCache.clear();
  trackCache.clear();
  state.home = null;
  state.detail = null;
  state.detailQuery = '';
  state.detailCtxKey = null;
  state.search.query = '';
  state.search.results = null;
  state.search.loading = false;
  state.search.suggestions = [];
  state.libraryUI.query = '';
  state.libraryUI.filter = 'all';
  state.libraryUI.results = null;
  state.libraryUI.loading = false;
}

let reconnectTimer = null;
let reconnectBusy = false;
let onlineWatchBound = false;

function setOfflineUI(isOffline) {
  state.offline = !!isOffline;
  const pill = $('#offline-pill');
  if (pill) pill.classList.toggle('hidden', !state.offline);
  document.body.classList.toggle('is-offline', state.offline);
}

async function sessionWithTimeout() {
  const controller = new AbortController();
  const timer = setTimeout(() => { try { controller.abort(); } catch { /* ignore */ } }, 4500);
  try {
    return await apiFetch('/api/auth/session', { signal: controller.signal });
  } finally { clearTimeout(timer); }
}

async function startSignedIn(account) {
  clearAccountClientState();
  state.account = account;
  state.accounts = [account];
  refreshAccountUI();
  hideAuthGate();
  await initOffline(account.id);
  ensurePersistentStorage().catch(() => {});
  const [library, savedPlayer] = await Promise.all([
    apiFetch('/api/library'), apiFetch('/api/state'),
  ]);
  setLibrary(library, { notify: false });
  restorePlayer(savedPlayer);
  state.ready = true;
  state.offlinePlayerDirty = false;
  setOfflineUI(false);
  resumeLibraryOps();
  startLibrarySync();
  await saveOfflineSnapshot({ account, library: state.library, player: capturePlayerSnapshot(), home: state.home });
  startRemoteBridge();
  await restoreSavedJam();
  await renderRoute();
}

// Offline start-up uses the last signed-in account and its saved snapshot.
// A failed session request never blocks access to that account's downloads.
async function startOffline(snapshot) {
  clearAccountClientState();
  const account = snapshot.account;
  state.account = account;
  state.accounts = [account];
  refreshAccountUI();
  hideAuthGate();
  await initOffline(account.id);
  setOfflineUI(true);
  setLibrary(snapshot.library || { liked: [], disliked: [], playlists: [], savedAlbums: [], savedArtists: [], recent: [], recentSearches: [] }, { notify: false });
  restorePlayer(snapshot.player || null);
  state.home = snapshot.home || null;
  state.ready = true;
  state.offlinePlayerDirty = false;
  bindOnlineReturn();
  await renderRoute();
}

async function reconnectAndSync(account) {
  if (!state.offline || reconnectBusy) return;
  reconnectBusy = true;
  try {
    // Push newer local playback state before pulling the server copy, so an
    // old server position cannot overwrite where the user is listening.
    if (state.offlinePlayerDirty) {
      try {
        await apiFetch('/api/state', { method: 'PUT', body: capturePlayerSnapshot() });
        state.offlinePlayerDirty = false;
      } catch { return; }
    }
    const [library, savedPlayer] = await Promise.all([
      apiFetch('/api/library'), apiFetch('/api/state'),
    ]);
    state.account = account;
    state.accounts = [account];
    refreshAccountUI();
    setLibrary(library, { notify: false });
    state.ready = true;
    setOfflineUI(false);
    resumeLibraryOps();
    startLibrarySync();
    if (state.player.playing) {
      // Live local playback is the newest state; send it to the server.
      state.offlinePlayerDirty = true;
      persistStateNow().catch(() => {});
    } else if (!state.offlinePlayerDirty && savedPlayer) {
      restorePlayer(savedPlayer);
    }
    ensurePersistentStorage().catch(() => {});
    await saveOfflineSnapshot({ account: state.account, library, player: capturePlayerSnapshot(), home: state.home });
    startRemoteBridge();
    await renderRoute();
    toast('Back online. Library updated.', '', 'check', 2200);
  } catch { /* Still offline; the next check tries again. */ }
  finally { reconnectBusy = false; }
}

async function tryReconnect() {
  if (!state.offline || reconnectBusy) return;
  try {
    const session = await sessionWithTimeout();
    if (!session || !session.authenticated || !session.account) return;
    await reconnectAndSync(session.account);
  } catch { /* No connection yet. */ }
}

function bindOnlineReturn() {
  if (onlineWatchBound) return;
  onlineWatchBound = true;
  window.addEventListener('online', () => { if (state.offline) tryReconnect(); });
  // iOS can keep the app suspended while the network comes back. Check when
  // the app becomes visible again and every 15 seconds while offline.
  reconnectTimer = setInterval(() => { if (state.offline) tryReconnect(); }, 15000);
  document.addEventListener('visibilitychange', () => {
    if (state.offline && document.visibilityState === 'visible') tryReconnect();
  });
}

async function handleAuthForm(form) {
  if (authSubmitting) return;
  const mode = form.dataset.mode === 'register' ? 'register' : 'login';
  const nameInput = form.querySelector('input[name="name"]');
  const passwordInput = form.querySelector('input[name="password"]');
  const name = (nameInput && nameInput.value.trim()) || '';
  const password = (passwordInput && passwordInput.value) || '';
  if (!name) {
    showAuthGate(mode, { error: 'Enter your account name.' });
    return;
  }
  if (mode === 'register' && password.length < 4) {
    showAuthGate(mode, { error: 'Use a password with at least 4 characters.', name });
    return;
  }
  authSubmitting = true;
  const button = form.querySelector('button[type="submit"]');
  if (button) button.disabled = true;
  try {
    const data = await apiFetch(`/api/auth/${mode}`, { method: 'POST', body: { name, password } });
    const account = data.account;
    if (!account) throw new Error('The server did not return the account.');
    if (data.version) state.version = data.version;
    await startSignedIn(account);
    toast(mode === 'register' ? `Created account "${account.name}"` : `Signed in as ${account.name}`, '', 'check');
  } catch (error) {
    showAuthGate(mode, { error: error.message || 'Could not sign in. Try again.', name });
  } finally {
    authSubmitting = false;
    if (button && button.isConnected) button.disabled = false;
  }
}

async function fullRefresh() {
  try { await persistStateNow(); } catch { /* best effort */ }
  try {
    if ('serviceWorker' in navigator) {
      const registrations = await navigator.serviceWorker.getRegistrations();
      await Promise.all(registrations.map((registration) => registration.unregister()));
    }
  } catch { /* ignore */ }
  try {
    if ('caches' in window) {
      const keys = await caches.keys();
      await Promise.all(keys.map((key) => caches.delete(key)));
    }
  } catch { /* ignore */ }
  try {
    const url = new URL(location.href);
    url.searchParams.set('refresh', Date.now().toString(36));
    location.replace(url.toString());
  } catch {
    location.reload();
  }
}

async function signOut() {
  try { await persistStateNow(); } catch { /* best effort */ }
  try { await apiFetch('/api/auth/logout', { method: 'POST' }); } catch { /* clear local view anyway */ }
  try { sessionStorage.removeItem('musify.jam'); } catch { /* ignore */ }
  try { localStorage.removeItem('musify.account'); } catch { /* ignore */ }
  await resetOffline();
  closeModal();
  location.reload();
}

async function changeAccountPassword(form) {
  if (state.modal.submitting) return;
  const currentInput = form.querySelector('input[name="currentPassword"]');
  const newInput = form.querySelector('input[name="newPassword"]');
  const newPassword = (newInput && newInput.value) || '';
  if (newPassword.length < 4) {
    toast('Use a password with at least 4 characters.', 'error');
    if (newInput) newInput.focus();
    return;
  }
  state.modal.submitting = true;
  const button = form.querySelector('button[type="submit"]');
  if (button) button.disabled = true;
  try {
    const body = { newPassword };
    if (currentInput) body.currentPassword = currentInput.value || '';
    const data = await apiFetch('/api/auth/password', { method: 'POST', body });
    const hadPassword = !!(state.account && state.account.hasPassword);
    if (data.account) state.account = data.account;
    else if (state.account) state.account = { ...state.account, hasPassword: true };
    state.accounts = state.account ? [state.account] : [];
    refreshAccountUI();
    closeModal();
    toast(hadPassword ? 'Password changed' : 'Password set', '', 'check');
  } catch (error) {
    toast(error.message || 'Could not update the password.', 'error', null, 4200);
  } finally {
    state.modal.submitting = false;
    if (button && button.isConnected) button.disabled = false;
  }
}

async function renameAccount(form) {
  if (state.modal.submitting) return;
  const id = form.dataset.id || '';
  const input = form.querySelector('input[name="name"]');
  const name = (input && input.value.trim()) || '';
  if (!name) { toast('Enter an account name.', 'error'); if (input) input.focus(); return; }
  state.modal.submitting = true;
  const button = form.querySelector('button[type="submit"]');
  if (button) button.disabled = true;
  try {
    const data = await apiFetch(`/api/accounts/${encodeURIComponent(id)}`, { method: 'PUT', body: { name } });
    const renamed = data.account || (state.accounts || []).find((account) => account.id === id);
    closeModal();
    if (state.account && state.account.id === id && renamed) {
      state.account = renamed;
      state.accounts = [renamed];
      refreshAccountUI();
      if (state.route.name === 'liked') await renderRoute();
    }
    toast('Account renamed', '', 'check');
  } catch (error) {
    toast(error.message || 'Could not rename the account.', 'error', null, 4200);
  } finally {
    state.modal.submitting = false;
    if (button && button.isConnected) button.disabled = false;
  }
}

function confirmDeleteAccount(account) {
  if (!account) return;
  openConfirm({
    title: `Delete account "${account.name}"?`,
    message: 'This removes the account, its liked songs, playlists, saved albums and queue from the server. This cannot be undone.',
    confirmLabel: 'Delete account', danger: true,
    onConfirm: async () => {
      await apiFetch(`/api/accounts/${encodeURIComponent(account.id)}`, { method: 'DELETE' });
      try { sessionStorage.removeItem('musify.jam'); } catch { /* ignore */ }
      closeModal();
      toast(`Deleted account "${account.name}"`, '', 'trash');
      setTimeout(() => location.reload(), 250);
    },
  });
}

function readAvatarFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('Could not read that image.'));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error('That file is not a valid image.'));
      img.onload = () => {
        const size = 256;
        const canvas = document.createElement('canvas');
        canvas.width = size;
        canvas.height = size;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#181818';
        ctx.fillRect(0, 0, size, size);
        const side = Math.min(img.naturalWidth || img.width, img.naturalHeight || img.height);
        const sx = ((img.naturalWidth || img.width) - side) / 2;
        const sy = ((img.naturalHeight || img.height) - side) / 2;
        ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size);
        resolve(canvas.toDataURL('image/jpeg', 0.86));
      };
      img.src = String(reader.result || '');
    };
    reader.readAsDataURL(file);
  });
}

async function saveAvatar(image, message) {
  if (!state.account) return;
  const id = state.account.id;
  try {
    const data = await apiFetch(`/api/accounts/${encodeURIComponent(id)}/avatar`, { method: 'PUT', body: { image } });
    const account = data.account || state.account;
    state.account = account;
    state.accounts = [account];
    refreshAccountUI();
    openProfileModal();
    toast(message, '', 'check');
  } catch (error) {
    toast(error.message || 'Could not save the profile picture.', 'error', null, 4200);
  }
}

async function changeAvatarFile(input) {
  const file = input && input.files && input.files[0];
  if (!file) return;
  if (!/^image\/(png|jpeg|webp)$/i.test(file.type)) {
    toast('Use a PNG, JPEG or WebP image.', 'error');
    input.value = '';
    return;
  }
  if (file.size > 10 * 1024 * 1024) {
    toast('Use an image smaller than 10 MB.', 'error');
    input.value = '';
    return;
  }
  try {
    const image = await readAvatarFile(file);
    await saveAvatar(image, 'Profile picture updated');
  } catch (error) {
    toast(error.message || 'Could not read that image.', 'error');
  }
  input.value = '';
}

// ── Click actions ───────────────────────────────────────────────────────────
async function handleAction(el) {
  const action = el.dataset.action;
  const id = el.dataset.id || '';
  switch (action) {
    // Navigation and page controls
    case 'history-back': window.history.back(); break;
    case 'history-forward': window.history.forward(); break;
    case 'goto-search': navigate('/search'); break;
    case 'goto-downloads': navigate('/downloads'); break;
    case 'goto-library': navigate('/library'); break;
    case 'reload-home': case 'retry-route': await renderRoute(); break;
    case 'full-refresh': await fullRefresh(); break;
    case 'retry-search': await runSearch(state.search.query, state.search.filter); break;
    case 'reload-search-idle': state.moods = null; state.moodsError = null; renderSearchIdle(); break;
    case 'open-browse': navigate(`/browse?params=${encodeURIComponent(el.dataset.params || '')}&title=${encodeURIComponent(el.dataset.title || 'Browse')}`); break;
    case 'recent-search': {
      const input = $('#search-input');
      if (input) input.value = el.dataset.q || '';
      submitSearch(el.dataset.q || '');
      break;
    }
    case 'clear-searches':
      try {
        await apiFetch('/api/search/recent', { method: 'DELETE' });
        if (state.library) state.library.recentSearches = [];
        renderSearchIdle();
        toast('Recent searches cleared', '', 'trash', 1400);
      } catch (error) { toast(error.message || 'Could not clear recent searches.', 'error'); }
      break;
    case 'clear-search': {
      const input = $('#search-input');
      if (input) { input.value = ''; input.focus(); }
      handleSearchInput('');
      break;
    }
    case 'set-search-filter': {
      const filter = el.dataset.filter || 'all';
      state.search.filter = filter;
      updateSearchUrl(state.search.query, filter);
      await runSearch(state.search.query, filter);
      break;
    }
    case 'pick-suggestion': pickSuggestion(el.dataset.q || ''); break;
    case 'clear-find': {
      const input = $('#find-input');
      if (input) { input.value = ''; input.focus(); }
      applyDetailFind('');
      break;
    }
    case 'open-profile': openProfileModal(); break;
    case 'pick-avatar': {
      const input = $('#account-avatar-input');
      if (input) input.click();
      break;
    }
    case 'remove-avatar': await saveAvatar('', 'Profile picture removed'); break;
    case 'auth-tab': showAuthGate(el.dataset.mode === 'register' ? 'register' : 'login'); break;
    case 'sign-out': await signOut(); break;
    case 'rename-account': {
      const account = state.account;
      if (account && (!id || account.id === id)) openRenameAccountModal(account);
      break;
    }
    case 'delete-account': {
      const account = state.account;
      if (account && (!id || account.id === id)) confirmDeleteAccount(account);
      break;
    }
    case 'boot-retry': await boot(); break;

    // Quick search
    case 'open-quick': openQuickSearch(); break;
    case 'close-quick': closeQuickSearch(); break;
    case 'quick-open': openQuickItem(Number(el.dataset.index)); break;

    // Player transport
    case 'open-devices': await openDevices(); break;
    case 'toggle-output': await toggleOutputDevice(el.dataset.deviceId || ''); break;
    case 'toggle-play': togglePlay(); break;
    case 'next': nextTrack(); break;
    case 'prev': prevTrack(); break;
    case 'toggle-shuffle': toggleShuffle(); break;
    case 'toggle-repeat': cycleRepeat(); break;
    case 'toggle-mute': toggleMute(); break;
    case 'open-np': openNp(); break;
    case 'open-queue': openNp('queue'); break;
    case 'open-lyrics': openNp('lyrics'); break;
    case 'close-overlay': closeNp(); break;
    case 'np-tab': setNpTab(el.dataset.tab); break;
    case 'open-video': openVideo(); break;
    case 'close-video': closeVideo(); break;
    case 'lyrics-seek': {
      const start = Number(el.dataset.start);
      if (Number.isFinite(start) && state.np.lyrics && state.np.lyrics.data && state.np.lyrics.data.hasTimestamps) seekToLyric(start);
      break;
    }
    case 'lyrics-offset': changeLyricOffset(Number(el.dataset.delta) || 0); break;
    case 'toggle-lyrics-follow': toggleLyricsFollow(); break;

    // Jams
    case 'jam-host': await hostJam(); break;
    case 'jam-leave': await leaveJam(); break;
    case 'jam-end': await endJam(); break;
    case 'jam-kick': await kickJamMember(el.dataset.memberId || ''); break;
    case 'jam-copy': {
      const code = el.dataset.code || state.jam.code || '';
      if (code) await copyText(code, 'Jam code copied');
      break;
    }
    case 'jam-move': {
      const from = Number(el.dataset.from);
      const to = Number(el.dataset.to);
      if (Number.isInteger(from) && Number.isInteger(to)) await moveQueue(from, to);
      break;
    }
    case 'queue-play': {
      const index = Number(el.dataset.index);
      if (index === state.player.index) togglePlay();
      else playAtIndex(index);
      break;
    }
    case 'queue-remove': removeQueueIndex(Number(el.dataset.index)); break;
    case 'cache-track': await cacheTrackById(id); break;
    case 'clear-queue': clearQueue(); break;
    case 'start-radio': await startRadio(); break;
    case 'play-radio': playRadioAt(0); break;
    case 'radio-play': playRadioAt(Number(el.dataset.index) || 0); break;

    // Catalogue cards and track rows
    case 'play-card': await playCard(el.dataset.type || 'track', id, el); break;
    case 'row-play': await handleRowPlay(el.dataset.ctx, Number(el.dataset.index), id); break;
    case 'drag-handle': break;
    case 'track-menu': {
      const track = trackForId(id);
      if (track) openTrackMenu(track, el, trackMenuContext(el));
      break;
    }
    case 'track-menu-current': {
      const track = currentTrack();
      if (track) openTrackMenu(track, el);
      else toast('Nothing is playing yet.', '', 'note');
      break;
    }
    case 'toggle-like': await toggleLikeById(id); break;
    case 'toggle-like-current': await toggleLikeCurrent(); break;
    case 'toggle-dislike': await toggleDislikeById(id); break;
    case 'toggle-dislike-current': await toggleDislikeCurrent(); break;
    case 'add-current-to-playlist': {
      const track = currentTrack();
      if (track) openAddToPlaylist(track);
      else toast('Play a song first to add it to a playlist.', '', 'note');
      break;
    }
    case 'play-detail': playDetail(false); break;
    case 'shuffle-detail': playDetail(true); break;
    case 'play-artist': artistAction(false); break;
    case 'shuffle-artist': artistAction(true); break;
    case 'play-liked': playLiked(); break;
    case 'toggle-save-album':
      await toggleSaveAlbumById(id, state.detail && state.detail.id === id ? state.detail : null);
      break;
    case 'toggle-follow-artist':
      await toggleFollowArtistById(id, state.detail && state.detail.id === id ? state.detail : null);
      break;
    case 'copy-playlist-link':
      await copyText(`https://music.youtube.com/playlist?list=${encodeURIComponent(id)}`, 'YouTube Music playlist link copied');
      break;

    // Offline downloads
    case 'download-track': {
      const track = trackForId(id);
      if (track) await queueTrackDownload(track);
      break;
    }
    case 'download-collection':
      await startCollectionDownload(null, (state.detail && (state.detail.title || state.detail.name)) || 'Collection');
      break;
    case 'cancel-collection': cancelCollectionDownload(); break;
    case 'remove-download': {
      const entry = downloadedTracks().find((item) => item.id === id);
      const track = (entry && entry.track) || trackForId(id) || { id, title: 'this song' };
      confirmRemoveDownload(track);
      break;
    }
    case 'play-downloaded': {
      const list = downloadedTracks().map((item) => item.track).filter((track) => track && track.id);
      const at = list.findIndex((track) => track.id === id);
      if (list.length) await playQueue(list, at < 0 ? 0 : at, { type: 'downloads', id: 'downloads', title: 'Downloads' });
      break;
    }
    case 'play-downloads': {
      const list = downloadedTracks().map((item) => item.track).filter((track) => track && track.id);
      if (list.length) await playQueue(list, 0, { type: 'downloads', id: 'downloads', title: 'Downloads' });
      break;
    }
    case 'clear-downloads':
      openConfirm({
        title: 'Clear all downloads?',
        message: 'Every permanently downloaded song will be removed from this device. Temporary cache is separate and is not removed here. This cannot be undone.',
        confirmLabel: 'Clear all downloads', danger: true,
        onConfirm: async () => {
          await clearDownloads();
          closeModal();
          toast('All downloads removed', '', 'trash', 1800);
        },
      });
      break;
    case 'retry-download': await retryDownload(id); break;
    case 'cancel-download': cancelDownload(id); break;

    // Library
    case 'library-filter':
      state.libraryUI.filter = el.dataset.filter || 'all';
      if (state.route.name === 'library') await renderLibraryResults();
      break;
    case 'create-playlist': openPlaylistEditor({ mode: 'create' }); break;
    case 'create-playlist-for-track': {
      const track = state.modal.track || null;
      openPlaylistEditor({ mode: 'create', track });
      break;
    }
    case 'pick-playlist': {
      const track = state.modal.track;
      if (track) await addTrackToPlaylist(id, track);
      break;
    }
    case 'edit-playlist': {
      const playlist = findLocalPlaylist(id) || (state.detail && state.detail.id === id ? state.detail : null);
      if (playlist) openPlaylistEditor({ mode: 'edit', playlist });
      break;
    }
    case 'delete-playlist': {
      const playlist = findLocalPlaylist(id) || (state.detail && state.detail.id === id ? state.detail : null);
      if (playlist) confirmDeletePlaylist(playlist);
      break;
    }
    case 'playlist-menu': {
      const playlist = findLocalPlaylist(id);
      if (playlist) openPlaylistMenu(playlist, el);
      break;
    }
    case 'saved-item-menu': openSavedItemMenu(el.dataset.kind || 'album', id, el); break;

    // Modals
    case 'close-modal': closeModal(); break;
    case 'confirm-modal': {
      if (state.modal.submitting) break;
      const callback = state.modal.onConfirm;
      if (typeof callback === 'function') {
        state.modal.submitting = true;
        el.disabled = true;
        try { await callback(); } catch (error) { toast(error.message || 'Something went wrong.', 'error'); } finally {
          state.modal.submitting = false;
          if (el.isConnected) el.disabled = false;
        }
      } else closeModal();
      break;
    }
    default: break;
  }
}

// ── Global event binding ────────────────────────────────────────────────────
let bound = false;

function bindEvents() {
  if (bound) return;
  bound = true;

  window.addEventListener('offline', () => {
    if (!state.ready || state.offline) return;
    setOfflineUI(true);
    if (state.account) saveOfflineSnapshot({ account: state.account, library: state.library, player: capturePlayerSnapshot(), home: state.home }).catch(() => {});
    bindOnlineReturn();
    toast('You are offline. Downloaded songs still play.', '', 'radio', 2600);
  });
  window.addEventListener('online', () => { if (state.offline) tryReconnect(); });

  window.addEventListener('musify:auth-required', () => {
    if (els.authGate && !els.authGate.classList.contains('hidden')) return;
    try { els.audio.pause(); } catch { /* ignore */ }
    closeMenu();
    closeModal();
    closeNp();
    closeVideo();
    state.ready = false;
    stopLibrarySync();
    showAuthGate('login', { notice: 'Your session ended. Sign in again.' });
  });

  // Mobile view is locked: block pinch-zoom and gesture zoom.
  document.addEventListener('gesturestart', (event) => event.preventDefault());
  document.addEventListener('gesturechange', (event) => event.preventDefault());
  document.addEventListener('touchmove', (event) => {
    if (event.touches && event.touches.length > 1) event.preventDefault();
  }, { passive: false });

  document.addEventListener('click', async (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;

    const menuChoice = target.closest('[data-menu-index]');
    if (menuChoice) {
      event.preventDefault();
      await activateMenuItem(Number(menuChoice.dataset.menuIndex));
      return;
    }
    if (!els.menuRoot.classList.contains('hidden') && !target.closest('#menu-root')) closeMenu();

    const actionEl = target.closest('[data-action]');
    const anchor = target.closest('a[href]');
    if (!target.closest('.search-top')) hideSearchSuggest();

    if (anchor && !anchor.dataset.action) {
      // Normal in-app link: let the hash change happen. Just close transient UI.
      if (!els.quickRoot.classList.contains('hidden')) closeQuickSearch();
      return;
    }
    if (!actionEl) {
      if (!els.quickRoot.classList.contains('hidden') && target.classList.contains('quick-backdrop')) closeQuickSearch();
      return;
    }
    if (actionEl.tagName === 'A' || actionEl.tagName === 'BUTTON') event.preventDefault();
    // A click inside a row that lands on an inner button/link belongs to that control.
    try { await handleAction(actionEl); } catch (error) {
      console.error(error);
      toast(error.message || 'Something went wrong.', 'error');
    }
  });

  document.addEventListener('submit', async (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.id === 'search-form') {
      event.preventDefault();
      const input = $('#search-input');
      submitSearch(input ? input.value : '');
    } else if (form.id === 'playlist-form') {
      event.preventDefault();
      await savePlaylistForm(form);
    } else if (form.id === 'auth-form') {
      event.preventDefault();
      await handleAuthForm(form);
    } else if (form.id === 'account-password-form') {
      event.preventDefault();
      await changeAccountPassword(form);
    } else if (form.id === 'account-rename-form') {
      event.preventDefault();
      await renameAccount(form);
    } else if (form.id === 'jam-join-form') {
      event.preventDefault();
      const input = $('#jam-code-input');
      await joinJam(input ? input.value : '');
    }
  });

  document.addEventListener('input', (event) => {
    const target = event.target;
    if (!target) return;
    if (target.id === 'search-input') handleSearchInput(target.value);
    else if (target.id === 'library-search') handleLibrarySearch(target.value);
    else if (target.id === 'find-input') applyDetailFind(target.value);
    else if (target.id === 'quick-input') handleQuickInput(target.value);
    else if (target.classList.contains('js-volume')) setVolume(Number(target.value));
    else if (target.classList.contains('js-seek')) {
      state.seeking = true;
      previewSeek(target);
    }
  });

  document.addEventListener('change', (event) => {
    const target = event.target;
    if (!target) return;
    if (target.classList.contains('js-seek')) {
      if (!target.disabled) finishSeek(target);
      else state.seeking = false;
    } else if (target.id === 'account-avatar-input') {
      changeAvatarFile(target);
    } else if (target.id === 'library-sort' || target.id === 'side-playlist-sort') {
      state.libraryUI.sort = target.value;
      saveLibrarySort(target.value);
      const sideSelect = $('#side-playlist-sort');
      if (sideSelect) sideSelect.value = target.value;
      const librarySelect = $('#library-sort');
      if (librarySelect) librarySelect.value = target.value;
      renderSidebar();
      if (state.route.name === 'library') renderLibraryResults();
    }
  });

  document.addEventListener('keydown', (event) => {
    const key = event.key;
    if ((event.ctrlKey || event.metaKey) && key.toLowerCase() === 'k') {
      event.preventDefault();
      if (!els.quickRoot.classList.contains('hidden')) closeQuickSearch();
      else openQuickSearch();
      return;
    }
    const quickOpen = !els.quickRoot.classList.contains('hidden');
    if (quickOpen) {
      if (key === 'Escape') { event.preventDefault(); closeQuickSearch(); }
      else if (key === 'ArrowDown') { event.preventDefault(); moveQuickActive(1); }
      else if (key === 'ArrowUp') { event.preventDefault(); moveQuickActive(-1); }
      else if (key === 'Enter') {
        event.preventDefault();
        if (state.quick.active >= 0 && state.quick.items[state.quick.active]) openQuickItem(state.quick.active);
        else submitQuickSearch();
      }
      return;
    }
    if (key === 'Escape') {
      if (state.video.open) { closeVideo(); return; }
      if (!els.menuRoot.classList.contains('hidden')) { closeMenu(); return; }
      if (!els.modalRoot.classList.contains('hidden')) { closeModal(); return; }
      if (state.np.open) { closeNp(); return; }
      const pop = $('#suggest-pop');
      if (pop && !pop.classList.contains('hidden')) hideSearchSuggest();
      return;
    }
    if (!els.modalRoot.classList.contains('hidden')) return;
    const tag = (event.target && event.target.tagName || '').toLowerCase();
    const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || (event.target && event.target.isContentEditable);
    if (typing) return;
    if (tag === 'button' || tag === 'a') return;
    if (event.code === 'Space') { event.preventDefault(); togglePlay(); }
    else if (event.shiftKey && key === 'ArrowRight') { event.preventDefault(); seekBy(5); }
    else if (event.shiftKey && key === 'ArrowLeft') { event.preventDefault(); seekBy(-5); }
  });

  document.addEventListener('contextmenu', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const row = target && target.closest('.track-row');
    if (!row) return;
    event.preventDefault();
    const track = trackForId(row.dataset.id);
    const context = trackMenuContext(row);
    if (track) openTrackMenu(track, { left: event.clientX, top: event.clientY, right: event.clientX, bottom: event.clientY, width: 0 }, context);
  });

  // Drag a playlist row to reorder it. The row menu also has Move up and Move down.
  let playlistDrag = null;
  document.addEventListener('dragstart', (event) => {
    const handle = event.target instanceof Element ? event.target.closest('.row-drag-handle[draggable="true"]') : null;
    const row = handle ? handle.closest('.track-row[data-playlist]') : null;
    if (!row) return;
    const from = Number(row.dataset.index);
    if (!Number.isInteger(from)) return;
    playlistDrag = { playlistId: row.dataset.playlist, from };
    row.classList.add('dragging');
    try {
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', String(from));
      event.dataTransfer.setDragImage(row, 16, 16);
    } catch { /* ignore */ }
  });
  document.addEventListener('dragend', () => {
    playlistDrag = null;
    $$('.track-row.dragging').forEach((item) => item.classList.remove('dragging'));
    $$('.track-row.drag-over').forEach((item) => item.classList.remove('drag-over'));
  });
  document.addEventListener('dragover', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.track-row[data-playlist]') : null;
    if (!row || !playlistDrag || row.dataset.playlist !== playlistDrag.playlistId) return;
    event.preventDefault();
    try { event.dataTransfer.dropEffect = 'move'; } catch { /* ignore */ }
    $$('.track-row.drag-over').forEach((item) => { if (item !== row) item.classList.remove('drag-over'); });
    row.classList.add('drag-over');
  });
  document.addEventListener('dragleave', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.track-row') : null;
    if (row) row.classList.remove('drag-over');
  });
  document.addEventListener('drop', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.track-row[data-playlist]') : null;
    if (!row || !playlistDrag || row.dataset.playlist !== playlistDrag.playlistId) return;
    event.preventDefault();
    const from = playlistDrag.from;
    const to = Number(row.dataset.index);
    const playlistId = playlistDrag.playlistId;
    playlistDrag = null;
    $$('.track-row.dragging').forEach((item) => item.classList.remove('dragging'));
    $$('.track-row.drag-over').forEach((item) => item.classList.remove('drag-over'));
    if (Number.isInteger(from) && Number.isInteger(to) && from !== to) reorderPlaylistTrack(playlistId, from, to);
  });

  // Drag to reorder upcoming songs in the queue.
  document.addEventListener('dragstart', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.queue-row[draggable="true"]') : null;
    if (!row) return;
    state.np.dragFrom = Number(row.dataset.index);
    row.classList.add('dragging');
    try {
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', String(state.np.dragFrom));
    } catch { /* ignore */ }
  });
  document.addEventListener('dragend', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.queue-row') : null;
    if (row) row.classList.remove('dragging');
    state.np.dragFrom = null;
    $$('.queue-row.drag-over').forEach((item) => item.classList.remove('drag-over'));
  });
  document.addEventListener('dragover', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.queue-row[draggable="true"]') : null;
    if (!row || state.np.dragFrom === null) return;
    event.preventDefault();
    try { event.dataTransfer.dropEffect = 'move'; } catch { /* ignore */ }
    row.classList.add('drag-over');
  });
  document.addEventListener('dragleave', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.queue-row') : null;
    if (row) row.classList.remove('drag-over');
  });
  document.addEventListener('drop', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.queue-row[draggable="true"]') : null;
    if (!row || state.np.dragFrom === null) return;
    event.preventDefault();
    const from = state.np.dragFrom;
    const to = Number(row.dataset.index);
    state.np.dragFrom = null;
    $$('.queue-row.drag-over').forEach((item) => item.classList.remove('drag-over'));
    if (Number.isInteger(from) && Number.isInteger(to)) moveQueue(from, to);
  });

  window.addEventListener('hashchange', () => { renderRoute(); });
  // Catch changes missed while the phone or tab was asleep.
  window.addEventListener('focus', () => { if (state.ready && state.account && !state.offline) syncLibraryNow(); });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && state.ready && state.account && !state.offline) syncLibraryNow();
  });
}

// ── Library change reactions ────────────────────────────────────────────────
onLibraryChange(() => {
  if (state.ready && state.account) {
    saveOfflineSnapshot({ account: state.account, library: state.library, player: capturePlayerSnapshot(), home: state.home }).catch(() => {});
  }
  if (state.route.name === 'library') {
    renderLibraryResults();
  } else if (state.route.name === 'liked') {
    const scroll = els.main.scrollTop;
    renderLiked(++state.renderToken);
    requestAnimationFrame(() => { els.main.scrollTop = scroll; });
  } else if (state.route.name === 'local') {
    const playlist = findLocalPlaylist(state.route.id);
    if (playlist) {
      const scroll = els.main.scrollTop;
      renderLocalPlaylist(++state.renderToken, state.route.id);
      requestAnimationFrame(() => { els.main.scrollTop = scroll; });
    }
  }
});

// ── Boot ────────────────────────────────────────────────────────────────────
async function boot() {
  if (!location.hash) {
    try { history.replaceState(null, '', '#/home'); } catch { /* ignore */ }
  }
  try {
    // Airplane mode or a known offline state: skip the network wait and open
    // the saved profile right away.
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      const snapshot = await loadOfflineSnapshot();
      if (snapshot) {
        await startOffline(snapshot);
        toast('You are offline. Playing from saved data.', '', 'radio', 2400);
        return;
      }
    }
    const session = await sessionWithTimeout();
    if (!session.authenticated || !session.account) {
      state.ready = false;
      setOfflineUI(false);
      showAuthGate('login');
      return;
    }
    if (session.version) state.version = session.version;
    try {
      await startSignedIn(session.account);
    } catch (error) {
      const snapshot = await loadOfflineSnapshot();
      if (snapshot) {
        await startOffline(snapshot);
        toast('You are offline. Playing from saved data.', '', 'radio', 2400);
        return;
      }
      throw error;
    }
  } catch (error) {
    const snapshot = await loadOfflineSnapshot();
    if (snapshot) {
      await startOffline(snapshot);
      toast('You are offline. Playing from saved data.', '', 'radio', 2400);
      return;
    }
    els.view.innerHTML = `<div class="page">${emptyStateHTML({
      iconName: 'radio', title: 'Could not start Musify',
      text: error.message || 'The local server did not answer.',
      actions: '<button class="pill-btn primary" type="button" data-action="boot-retry">Try again</button>',
    })}</div>`;
  }
}

function registerServiceWorker() {
  if (!('serviceWorker' in navigator)) return;
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/static/sw.js', { scope: '/' }).catch(() => { /* Plain HTTP on a LAN IP has no service worker. */ });
  });
}

bindEvents();
registerServiceWorker();
boot();
