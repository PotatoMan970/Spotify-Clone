// Offline audio storage: permanent downloads, the 30-song temporary prefetch
// cache and the local app snapshot. Both audio stores live in IndexedDB so
// they survive reloads, app closes and phone restarts (when the browser keeps
// the data). The service worker only caches the app shell.

import { state, toast } from './core.js';
import {
  PREFETCH_LIMIT, PREFETCH_CONCURRENCY, DOWNLOAD_CONCURRENCY, MAX_TEMP_COUNT, MAX_TEMP_BYTES,
  MAX_TRANSIENT_RETRIES, DownloadScheduler, selectPrefetchTracks, planPrune,
  parseContentRange, transientRetryable, backoffMs, isValidAudioBlob,
} from './offline-core.js';

const DB_NAME = 'musify-offline-audio';
const DB_VERSION = 2;
const AUDIO_STORE = 'audio'; // temporary rolling cache (kept from v1)
const DOWNLOAD_STORE = 'downloads'; // permanent download metadata
const DOWNLOAD_BLOB_STORE = 'downloadBlobs'; // permanent audio blobs
const META_STORE = 'meta'; // local snapshots and small settings
const STATUS_PREFIX = 'musify.downloads.status.';
const LAST_ACCOUNT_KEY = 'musify.lastAccount';
const TEMP_PREFETCH_LIMIT = PREFETCH_LIMIT;

let dbPromise = null;
let currentAccountId = '';
let loaded = false;
let loadPromise = null;
let persistedStorage = null;
let protectedTempIds = new Set();

const permanentMeta = new Map(); // id -> { track, size, savedAt, accountId }
const permanentBlobs = new Map();
const tempMeta = new Map(); // id -> { size, savedAt, accountId }
const tempBlobs = new Map();
const prefetchState = new Map(); // id -> { status, percent }
const downloadState = new Map(); // id -> { status, track, loaded, total, percent, error }
const tempFailures = new Map(); // id -> { count, at }
const tempQueued = new Set();
const tempControllers = new Map();
const downloadControllers = new Map();
const listeners = new Set();

function emit(kind = 'change', id = '') {
  for (const listener of Array.from(listeners)) {
    try { listener({ kind, id }); } catch { /* UI listeners must not break storage. */ }
  }
}

export function onOfflineChange(handler) {
  if (typeof handler === 'function') listeners.add(handler);
  return () => listeners.delete(handler);
}

export function fmtBytes(bytes) {
  const value = Math.max(0, Number(bytes) || 0);
  if (value < 1024) return `${Math.round(value)} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function loadStatusesFor(accountId) {
  const out = new Map();
  if (!accountId) return out;
  try {
    const raw = localStorage.getItem(STATUS_PREFIX + accountId);
    if (!raw) return out;
    const data = JSON.parse(raw);
    for (const [id, item] of Object.entries(data || {})) {
      if (!item || !item.track) continue;
      // iOS can suspend or close the PWA at any time. A download that was
      // running when the app closed is not complete, so show it as retryable.
      const status = item.status === 'failed' ? 'failed' : 'failed';
      const interrupted = item.status === 'queued' || item.status === 'downloading';
      out.set(id, {
        status,
        track: item.track,
        loaded: 0,
        total: 0,
        percent: 0,
        error: interrupted ? 'Interrupted when Musify closed. Tap Retry to start again.' : (item.error || 'Download failed.'),
      });
    }
  } catch { /* Private mode or bad JSON: start with no pending downloads. */ }
  return out;
}

function persistStatuses() {
  if (!currentAccountId) return;
  try {
    const out = {};
    for (const [id, item] of downloadState) {
      if (item.status === 'queued' || item.status === 'downloading' || item.status === 'failed') {
        out[id] = {
          track: item.track,
          status: item.status,
          error: item.error || '',
        };
      }
    }
    if (Object.keys(out).length) localStorage.setItem(STATUS_PREFIX + currentAccountId, JSON.stringify(out));
    else localStorage.removeItem(STATUS_PREFIX + currentAccountId);
  } catch { /* Status recovery is best-effort. */ }
}

// ── IndexedDB helpers ───────────────────────────────────────────────────────
function openOfflineDb() {
  if (!('indexedDB' in window)) return Promise.resolve(null);
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve) => {
    try {
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        // Upgrade in place: the old temporary audio store is never dropped.
        const db = request.result;
        if (!db.objectStoreNames.contains(AUDIO_STORE)) db.createObjectStore(AUDIO_STORE, { keyPath: 'id' });
        if (!db.objectStoreNames.contains(DOWNLOAD_STORE)) db.createObjectStore(DOWNLOAD_STORE, { keyPath: 'id' });
        if (!db.objectStoreNames.contains(DOWNLOAD_BLOB_STORE)) db.createObjectStore(DOWNLOAD_BLOB_STORE, { keyPath: 'id' });
        if (!db.objectStoreNames.contains(META_STORE)) db.createObjectStore(META_STORE, { keyPath: 'key' });
      };
      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => { try { db.close(); } catch { /* ignore */ } };
        resolve(db);
      };
      request.onerror = () => resolve(null);
      request.onblocked = () => resolve(null);
    } catch { resolve(null); }
  });
  return dbPromise;
}

function idbRead(storeName, action) {
  return openOfflineDb().then((db) => new Promise((resolve) => {
    if (!db) { resolve(null); return; }
    try {
      const tx = db.transaction(storeName, 'readonly');
      const request = action(tx.objectStore(storeName));
      tx.oncomplete = () => resolve(request ? request.result : null);
      tx.onerror = () => resolve(null);
      tx.onabort = () => resolve(null);
    } catch { resolve(null); }
  }));
}

// Writes reject on quota or transaction errors so callers can show a real
// message instead of silently losing a download.
function idbWrite(storeNames, action, mode = 'readwrite') {
  return openOfflineDb().then((db) => new Promise((resolve, reject) => {
    if (!db) { reject(new Error('Local storage is not available in this browser.')); return; }
    try {
      const tx = db.transaction(storeNames, mode);
      let request = null;
      tx.oncomplete = () => resolve(request ? request.result : undefined);
      tx.onerror = () => reject(tx.error || (request && request.error) || new Error('Could not save to local storage.'));
      tx.onabort = () => reject(tx.error || (request && request.error) || new Error('Could not save to local storage.'));
      request = action(tx, storeNames);
    } catch (error) { reject(error); }
  }));
}

// ── Loading account indexes ──────────────────────────────────────────────────
export function initOffline(accountId = '') {
  const nextId = accountId || '';
  if (loaded && currentAccountId === nextId) return Promise.resolve();
  currentAccountId = nextId;
  loaded = false;
  const run = async () => {
    // Stop jobs that belong to the previous account.
    for (const controller of downloadControllers.values()) { try { controller.abort(); } catch { /* ignore */ } }
    for (const controller of tempControllers.values()) { try { controller.abort(); } catch { /* ignore */ } }
    downloadScheduler.cancelAll();
    prefetchScheduler.cancelAll();
    tempQueued.clear();
    permanentMeta.clear();
    permanentBlobs.clear();
    tempMeta.clear();
    tempBlobs.clear();
    prefetchState.clear();
    downloadState.clear();
    tempFailures.clear();
    tempControllers.clear();
    downloadControllers.clear();
    protectedTempIds = new Set();
    if (!nextId) { loaded = true; emit('account'); return; }
    const [downloads, audio] = await Promise.all([
      idbRead(DOWNLOAD_STORE, (store) => store.getAll()),
      idbRead(AUDIO_STORE, (store) => store.getAll()),
    ]);
    for (const item of Array.isArray(downloads) ? downloads : []) {
      if (!item || !item.id || !item.track) continue;
      if (item.accountId && item.accountId !== nextId) continue;
      permanentMeta.set(item.id, { track: item.track, size: Number(item.size) || 0, savedAt: Number(item.savedAt) || 0, accountId: item.accountId || nextId });
    }
    // Temporary cache entries belong to an account. Old v1 entries have no
    // owner; keep them only for the signed-in account that is loading now.
    for (const item of Array.isArray(audio) ? audio : []) {
      if (!item || !item.id) continue;
      if (item.accountId && item.accountId !== nextId) continue;
      if (permanentMeta.has(item.id)) continue;
      tempMeta.set(item.id, { size: Number(item.size) || (item.blob && item.blob.size) || 0, savedAt: Number(item.savedAt) || 0, accountId: item.accountId || nextId });
    }
    for (const [id, entry] of loadStatusesFor(nextId)) {
      if (!permanentMeta.has(id)) downloadState.set(id, entry);
    }
    loaded = true;
    emit('account');
  };
  loadPromise = run();
  return loadPromise;
}

function ensureLoaded() {
  if (loaded && loadPromise) return loadPromise;
  if (!loaded) return initOffline(currentAccountId || (state.account && state.account.id) || '');
  return Promise.resolve();
}

export async function resetOffline() {
  // Called on sign out. Keeps downloaded audio on the device, but clears the
  // automatic offline profile pointer so a signed-out browser does not open
  // someone's snapshot offline.
  try { localStorage.removeItem(LAST_ACCOUNT_KEY); } catch { /* ignore */ }
  currentAccountId = '';
  loaded = false;
  loadPromise = null;
  emit('account');
}

// ── Permanent downloads ──────────────────────────────────────────────────────
export function isPermanentlyDownloaded(id) {
  return !!id && permanentMeta.has(id);
}

export function downloadedTracks() {
  return Array.from(permanentMeta.values())
    .sort((a, b) => (b.savedAt || 0) - (a.savedAt || 0))
    .map((item) => ({ ...item }));
}

export function downloadStatusFor(id) {
  return downloadState.get(id) || null;
}

export function failedDownloads() {
  return Array.from(downloadState.entries())
    .filter(([, item]) => item.status === 'failed')
    .map(([id, item]) => ({ id, ...item }));
}

export function pendingDownloads() {
  return Array.from(downloadState.entries())
    .filter(([, item]) => item.status === 'queued' || item.status === 'downloading')
    .map(([id, item]) => ({ id, ...item }));
}

export function activeDownloadCount() {
  let count = 0;
  for (const item of downloadState.values()) {
    if (item.status === 'queued' || item.status === 'downloading') count += 1;
  }
  return count;
}

function streamPathFor(trackId) {
  const params = new URLSearchParams();
  const accountId = (state.account && state.account.id) || currentAccountId;
  if (accountId) params.set('account', accountId);
  const suffix = params.toString();
  return `/api/stream/${encodeURIComponent(trackId)}${suffix ? `?${suffix}` : ''}`;
}

function abortError() {
  try { return new DOMException('Download cancelled', 'AbortError'); } catch { const error = new Error('Download cancelled'); error.name = 'AbortError'; return error; }
}

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      if (signal) signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => { clearTimeout(timer); reject(abortError()); };
    if (signal) {
      if (signal.aborted) { clearTimeout(timer); reject(abortError()); return; }
      signal.addEventListener('abort', onAbort, { once: true });
    }
  });
}

function setDownloadState(id, patch) {
  const previous = downloadState.get(id) || {};
  const next = { ...previous, ...patch };
  downloadState.set(id, next);
  emit('download', id);
  return next;
}

async function runDownload(track) {
  const id = track.id;
  const controller = new AbortController();
  downloadControllers.set(id, controller);
  setDownloadState(id, { status: 'downloading', track, loaded: 0, total: 0, percent: 0, error: '' });
  persistStatuses();
  let chunks = [];
  let received = 0;
  let total = 0;
  let mime = 'audio/mp4';
  let attempt = 0;
  let lastEmit = 0;
  try {
    for (;;) {
      try {
        if (controller.signal.aborted) throw abortError();
        const rangeHeaders = received > 0 ? { Range: `bytes=${received}-` } : {};
        const response = await fetch(streamPathFor(id), {
          credentials: 'same-origin', cache: 'no-store', headers: rangeHeaders, signal: controller.signal,
        });
        if (response.status === 416 && received > 0) {
          // The server no longer has the same file. Start again from zero.
          chunks = []; received = 0; total = 0;
          if (attempt < MAX_TRANSIENT_RETRIES) { attempt += 1; continue; }
          throw new Error('The server could not resume this download.');
        }
        if (!response.ok) {
          if (transientRetryable(response.status) && attempt < MAX_TRANSIENT_RETRIES) {
            attempt += 1;
            await wait(backoffMs(attempt - 1), controller.signal);
            continue;
          }
          if (response.status === 401) throw new Error('Sign in again to download songs.');
          if (response.status === 404) throw new Error('This song is not available to download.');
          throw new Error(`Download failed (${response.status}).`);
        }
        let reset = false;
        if (response.status === 206) {
          const range = parseContentRange(response.headers.get('content-range'));
          if (!range || range.start !== received) reset = true;
          else total = range.total || total;
        } else {
          if (received > 0) reset = true;
          total = Number(response.headers.get('content-length')) || 0;
        }
        if (reset) { chunks = []; received = 0; }
        const type = String(response.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
        if (type.startsWith('audio/')) mime = type;
        if (!response.body || typeof response.body.getReader !== 'function') {
          const blob = await response.blob();
          chunks = [blob];
          received = blob.size;
        } else {
          const reader = response.body.getReader();
          for (;;) {
            const step = await reader.read();
            if (step.done) break;
            const chunk = step.value;
            if (!chunk) continue;
            chunks.push(chunk);
            received += chunk.length || 0;
            const now = Date.now();
            const percent = total > 0 ? Math.min(99, Math.floor((received / total) * 100)) : 0;
            if (now - lastEmit > 100 || percent >= 99) {
              lastEmit = now;
              setDownloadState(id, { loaded: received, total, percent });
            }
          }
        }
        break;
      } catch (error) {
        if (error && error.name === 'AbortError') throw error;
        const network = error instanceof TypeError || /fetch|network/i.test(String(error && error.message));
        if ((network || error === undefined) && attempt < MAX_TRANSIENT_RETRIES) {
          attempt += 1;
          await wait(backoffMs(attempt - 1), controller.signal);
          continue; // resume from `received` with a Range request
        }
        throw error;
      }
    }
    const blob = new Blob(chunks, { type: mime });
    if (!isValidAudioBlob(blob)) throw new Error('The downloaded file was empty or not audio.');
    if (permanentMeta.has(id)) {
      setDownloadState(id, { status: 'done', loaded: blob.size, total: blob.size, percent: 100 });
      persistStatuses();
      return;
    }
    const savedAt = Date.now();
    const meta = { id, track, size: blob.size, savedAt, accountId: currentAccountId || (state.account && state.account.id) || '' };
    try {
      await idbWrite([DOWNLOAD_STORE, DOWNLOAD_BLOB_STORE], (tx) => {
        tx.objectStore(DOWNLOAD_STORE).put(meta);
        return tx.objectStore(DOWNLOAD_BLOB_STORE).put({ id, blob });
      });
    } catch (error) {
      const name = String((error && error.name) || '');
      if (name === 'QuotaExceededError' || /quota/i.test(String(error && error.message))) {
        throw new Error('Not enough storage on this device. Free some space and try again.');
      }
      throw error;
    }
    permanentMeta.set(id, { track, size: blob.size, savedAt, accountId: meta.accountId });
    permanentBlobs.set(id, blob);
    setDownloadState(id, { status: 'done', loaded: blob.size, total: blob.size, percent: 100, error: '' });
    persistStatuses();
    // The permanent copy replaces the temporary one, so keep only one copy.
    await deleteTempCopy(id);
    emit('download', id);
    await pruneTempCache(protectedTempIds);
  } catch (error) {
    const cancelled = error && error.name === 'AbortError';
    if (cancelled) {
      downloadState.set(id, { status: 'cancelled', track, loaded: 0, total: 0, percent: 0, error: '' });
      persistStatuses();
      emit('download', id);
    } else {
      const message = (error && error.message) || 'Download failed.';
      setDownloadState(id, { status: 'failed', track, error: message });
      persistStatuses();
      emit('download', id);
    }
  } finally {
    downloadControllers.delete(id);
  }
}

const downloadScheduler = new DownloadScheduler({
  concurrency: DOWNLOAD_CONCURRENCY,
  runner: (track) => runDownload(track),
});

export async function downloadTrack(track, { priority = 0 } = {}) {
  if (!track || !track.id) return false;
  await ensureLoaded();
  const id = track.id;
  if (permanentMeta.has(id)) return false;
  const existing = downloadState.get(id);
  if (existing && (existing.status === 'queued' || existing.status === 'downloading')) return false;
  if (state.offline || (typeof navigator !== 'undefined' && navigator.onLine === false)) {
    setDownloadState(id, { status: 'failed', track, error: 'You are offline. Connect to the internet, then retry.' });
    persistStatuses();
    return false;
  }
  setDownloadState(id, { status: 'queued', track, loaded: 0, total: 0, percent: 0, error: '' });
  persistStatuses();
  downloadScheduler.enqueue(id, track, { priority });
  return true;
}

export async function downloadCollection(tracks, { title = 'Collection' } = {}) {
  await ensureLoaded();
  const clean = (tracks || []).filter((track) => track && track.id);
  const queued = [];
  const skipped = [];
  // Closest tracks get priority; concurrency still limits real requests.
  let order = 0;
  for (const track of clean) {
    if (permanentMeta.has(track.id)) { skipped.push(track.id); continue; }
    const existing = downloadState.get(track.id);
    if (existing && (existing.status === 'queued' || existing.status === 'downloading')) { skipped.push(track.id); continue; }
    const ok = await downloadTrack(track, { priority: Math.max(1, 500 - order) });
    order += 1;
    if (ok) queued.push(track.id); else skipped.push(track.id);
  }
  return { queued, skipped, title };
}

export function cancelDownload(id) {
  if (!id) return;
  const controller = downloadControllers.get(id);
  if (controller) { try { controller.abort(); } catch { /* ignore */ } }
  downloadScheduler.cancel(id);
  const existing = downloadState.get(id);
  if (existing && existing.status !== 'done' && !permanentMeta.has(id)) {
    downloadState.set(id, { ...existing, status: 'cancelled', loaded: 0, total: 0, percent: 0, error: '' });
    emit('download', id);
  }
  persistStatuses();
}

export function cancelDownloads(ids) {
  for (const id of ids || []) cancelDownload(id);
}

export function retryDownload(id) {
  const entry = downloadState.get(id);
  const track = entry && entry.track;
  if (!track) return Promise.resolve(false);
  downloadState.delete(id);
  return downloadTrack(track, { priority: 900 });
}

export async function removeDownload(id) {
  if (!id) return false;
  await ensureLoaded();
  try {
    await idbWrite([DOWNLOAD_STORE, DOWNLOAD_BLOB_STORE], (tx) => {
      tx.objectStore(DOWNLOAD_STORE).delete(id);
      return tx.objectStore(DOWNLOAD_BLOB_STORE).delete(id);
    });
  } catch { /* Still remove the in-memory index so the UI stays honest. */ }
  permanentMeta.delete(id);
  permanentBlobs.delete(id);
  emit('download', id);
  return true;
}

export async function clearDownloads() {
  await ensureLoaded();
  downloadScheduler.cancelAll();
  for (const controller of downloadControllers.values()) { try { controller.abort(); } catch { /* ignore */ } }
  const ids = Array.from(permanentMeta.keys());
  try {
    await idbWrite([DOWNLOAD_STORE, DOWNLOAD_BLOB_STORE], (tx) => {
      const meta = tx.objectStore(DOWNLOAD_STORE);
      const blobs = tx.objectStore(DOWNLOAD_BLOB_STORE);
      for (const id of ids) { meta.delete(id); blobs.delete(id); }
    });
  } catch { /* ignore storage errors after an explicit clear */ }
  permanentMeta.clear();
  permanentBlobs.clear();
  for (const [id, item] of Array.from(downloadState.entries())) {
    if (item.status !== 'done' && !permanentMeta.has(id)) downloadState.delete(id);
  }
  persistStatuses();
  emit('download', '');
  return ids.length;
}

// ── Temporary rolling prefetch cache ─────────────────────────────────────────
export function isTempCached(id) {
  return !!id && tempMeta.has(id);
}

export function prefetchPercentFor(id) {
  if (!id) return 0;
  if (tempMeta.has(id)) return 100;
  const item = prefetchState.get(id);
  if (item && item.status === 'fetching') return Math.max(0, Math.min(99, Math.round(Number(item.percent) || 0)));
  return 0;
}

export function isPrefetching(id) {
  return prefetchScheduler.has(id) || tempControllers.has(id);
}

function setPrefetchState(id, patch) {
  const previous = prefetchState.get(id) || {};
  prefetchState.set(id, { ...previous, ...patch });
  emit('temp', id);
}

async function deleteTempCopy(id) {
  try {
    await idbWrite([AUDIO_STORE], (tx) => tx.objectStore(AUDIO_STORE).delete(id));
  } catch { /* ignore */ }
  tempMeta.delete(id);
  tempBlobs.delete(id);
  prefetchState.delete(id);
  emit('temp', id);
}

export async function pruneTempCache(keepIds = new Set()) {
  const items = Array.from(tempMeta.entries()).map(([id, item]) => ({ id, size: item.size || 0, savedAt: item.savedAt || 0 }));
  const remove = planPrune({ items, protectedIds: keepIds, maxCount: MAX_TEMP_COUNT, maxBytes: MAX_TEMP_BYTES });
  for (const id of remove) await deleteTempCopy(id);
}

async function runTempFetch(track) {
  const id = track.id;
  if (!id) return;
  await ensureLoaded();
  if (permanentMeta.has(id)) {
    if (tempMeta.has(id)) await deleteTempCopy(id);
    return;
  }
  if (tempMeta.has(id)) { setPrefetchState(id, { status: 'done', percent: 100 }); return; }
  if (tempControllers.has(id)) return;
  const controller = new AbortController();
  tempControllers.set(id, controller);
  setPrefetchState(id, { status: 'fetching', percent: 0 });
  try {
    const response = await fetch(streamPathFor(id), {
      credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const total = Number(response.headers.get('content-length')) || 0;
    const type = String(response.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
    let blob;
    if (response.body && typeof response.body.getReader === 'function') {
      const reader = response.body.getReader();
      const chunks = [];
      let received = 0;
      let lastEmit = 0;
      for (;;) {
        const step = await reader.read();
        if (step.done) break;
        const chunk = step.value;
        if (!chunk) continue;
        chunks.push(chunk);
        received += chunk.length || 0;
        const now = Date.now();
        const percent = total > 0 ? Math.min(99, Math.floor((received / total) * 100)) : 50;
        if (now - lastEmit > 150) { lastEmit = now; setPrefetchState(id, { percent }); }
      }
      blob = new Blob(chunks, { type: type || 'audio/mp4' });
    } else {
      blob = await response.blob();
    }
    if (!isValidAudioBlob(blob)) throw new Error('The response was empty or not audio.');
    if (permanentMeta.has(id)) return;
    const savedAt = Date.now();
    const accountId = currentAccountId || (state.account && state.account.id) || '';
    await idbWrite([AUDIO_STORE], (tx) => tx.objectStore(AUDIO_STORE).put({ id, blob, savedAt, size: blob.size, accountId }));
    tempMeta.set(id, { size: blob.size, savedAt, accountId });
    tempBlobs.set(id, blob);
    prefetchState.set(id, { status: 'done', percent: 100 });
    tempFailures.delete(id);
    await pruneTempCache(protectedTempIds);
  } catch (error) {
    if (error && error.name === 'AbortError') return;
    const previous = tempFailures.get(id) || { count: 0 };
    tempFailures.set(id, { count: previous.count + 1, at: Date.now() });
    prefetchState.delete(id);
  } finally {
    tempControllers.delete(id);
    tempQueued.delete(id);
    emit('temp', id);
  }
}

const prefetchScheduler = new DownloadScheduler({
  concurrency: PREFETCH_CONCURRENCY,
  runner: (track) => runTempFetch(track),
});

// Called by the player whenever the queue or current track changes. `upcoming`
// is the actual queue order (shuffle and repeat already applied). Only the
// next 30 eligible songs are fetched; the current song is urgent.
export async function schedulePrefetch({ current = null, upcoming = [] } = {}) {
  await ensureLoaded();
  if (state.offline || (typeof navigator !== 'undefined' && navigator.onLine === false)) return;
  const now = Date.now();
  const blocked = new Set();
  for (const [id, failure] of tempFailures) {
    if (failure.count >= 3) blocked.add(id);
    else if (now - failure.at < backoffMs(Math.max(0, failure.count - 1))) blocked.add(id);
  }
  const downloaded = new Set(permanentMeta.keys());
  const cached = new Set(tempMeta.keys());
  const desired = selectPrefetchTracks({
    current, upcoming, downloaded, cached, blocked, limit: TEMP_PREFETCH_LIMIT,
  });
  const desiredIds = new Set(desired.map((track) => track.id));
  protectedTempIds = new Set();
  if (current && current.id) protectedTempIds.add(current.id);
  for (const track of upcoming) if (track && track.id) protectedTempIds.add(track.id);

  // Drop prefetches that are no longer near the current song.
  for (const id of Array.from(tempQueued)) {
    if (!desiredIds.has(id)) {
      prefetchScheduler.cancel(id);
      tempQueued.delete(id);
      if (!tempMeta.has(id)) prefetchState.delete(id);
      emit('temp', id);
    }
  }
  for (const [id, controller] of Array.from(tempControllers)) {
    if (!desiredIds.has(id)) { try { controller.abort(); } catch { /* ignore */ } }
  }
  let order = 0;
  for (const track of desired) {
    const id = track.id;
    if (prefetchScheduler.has(id) || tempControllers.has(id)) continue;
    const priority = current && id === current.id ? 10000 : Math.max(1, 500 - order);
    prefetchScheduler.enqueue(id, track, { priority });
    tempQueued.add(id);
    order += 1;
  }
  await pruneTempCache(new Set([...protectedTempIds, ...desiredIds]));
}

export async function cacheTrackManually(track) {
  if (!track || !track.id) return;
  await ensureLoaded();
  const title = track.title || 'This song';
  if (permanentMeta.has(track.id)) { toast(`"${title}" is already downloaded on this device.`, '', 'check'); return; }
  if (tempMeta.has(track.id)) { toast(`"${title}" is already saved on this device.`, '', 'check'); return; }
  if (state.offline) { toast('You are offline. Connect to the internet to save songs.', 'error'); return; }
  if (tempControllers.has(track.id)) return;
  tempFailures.delete(track.id);
  protectedTempIds.add(track.id);
  await runTempFetch(track);
  if (tempMeta.has(track.id)) toast(`Saved "${title}" on this device.`, '', 'check');
  else toast(`Could not save "${title}".`, 'error');
}

// ── Playback source selection ─────────────────────────────────────────────────
export async function getPlaybackBlob(id) {
  if (!id) return { blob: null, source: '' };
  await ensureLoaded();
  if (permanentMeta.has(id)) {
    let blob = permanentBlobs.get(id);
    if (!blob) {
      const entry = await idbRead(DOWNLOAD_BLOB_STORE, (store) => store.get(id));
      if (entry && entry.blob instanceof Blob && entry.blob.size > 0) {
        blob = entry.blob;
        permanentBlobs.set(id, blob);
      }
    }
    if (blob) return { blob, source: 'download' };
  }
  if (tempMeta.has(id)) {
    let blob = tempBlobs.get(id);
    if (!blob) {
      const entry = await idbRead(AUDIO_STORE, (store) => store.get(id));
      if (entry && entry.blob instanceof Blob && entry.blob.size > 0) {
        blob = entry.blob;
        tempBlobs.set(id, blob);
      }
    }
    if (blob) return { blob, source: 'cache' };
  }
  return { blob: null, source: '' };
}

export function memoryBlobFor(id) {
  return permanentBlobs.get(id) || tempBlobs.get(id) || null;
}

// ── Local snapshot for offline start-up ──────────────────────────────────────
export function rememberLastAccount(account) {
  if (!account || !account.id) return;
  try { localStorage.setItem(LAST_ACCOUNT_KEY, JSON.stringify({ id: account.id, name: account.name || '', version: state.version || '' })); } catch { /* ignore */ }
}

export function lastAccountInfo() {
  try {
    const raw = localStorage.getItem(LAST_ACCOUNT_KEY);
    if (!raw) return null;
    const data = JSON.parse(raw);
    return data && data.id ? data : null;
  } catch { return null; }
}

export async function saveOfflineSnapshot({ account, library = null, player = null, home = null } = {}) {
  if (!account || !account.id) return;
  rememberLastAccount(account);
  const value = {
    account,
    library: library || null,
    player: player || null,
    home: home || null,
    version: state.version || '',
    savedAt: Date.now(),
  };
  try {
    await idbWrite([META_STORE], (tx) => tx.objectStore(META_STORE).put({ key: `snapshot:${account.id}`, value }));
  } catch { /* Snapshot is best-effort (private mode or full storage). */ }
}

export async function loadOfflineSnapshot() {
  const last = lastAccountInfo();
  if (!last) return null;
  const entry = await idbRead(META_STORE, (store) => store.get(`snapshot:${last.id}`));
  if (!entry || !entry.value || !entry.value.account) return null;
  return entry.value;
}

// ── Storage information and persistent storage request ───────────────────────
export async function ensurePersistentStorage() {
  if (persistedStorage !== null) return persistedStorage;
  try {
    if (typeof navigator === 'undefined' || !navigator.storage) return (persistedStorage = false);
    if (typeof navigator.storage.persisted === 'function') {
      const already = await navigator.storage.persisted();
      if (already) { persistedStorage = true; return true; }
    }
    if (typeof navigator.storage.persist === 'function') {
      persistedStorage = !!(await navigator.storage.persist());
      emit('storage');
      return persistedStorage;
    }
  } catch { /* Not supported: treat as not granted. */ }
  persistedStorage = false;
  return false;
}

export async function getStorageInfo() {
  await ensureLoaded();
  let downloadBytes = 0;
  for (const item of permanentMeta.values()) downloadBytes += Number(item.size) || 0;
  let tempBytes = 0;
  for (const item of tempMeta.values()) tempBytes += Number(item.size) || 0;
  let estimate = null;
  try {
    if (typeof navigator !== 'undefined' && navigator.storage && typeof navigator.storage.estimate === 'function') {
      const result = await navigator.storage.estimate();
      estimate = { usage: Number(result.usage) || 0, quota: Number(result.quota) || 0 };
    }
  } catch { estimate = null; }
  if (persistedStorage === null) await ensurePersistentStorage();
  return {
    downloadCount: permanentMeta.size,
    downloadBytes,
    tempCount: tempMeta.size,
    tempBytes,
    estimate,
    persisted: persistedStorage,
    persistentSupported: !!(typeof navigator !== 'undefined' && navigator.storage && typeof navigator.storage.persist === 'function'),
  };
}
