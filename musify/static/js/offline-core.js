// Pure offline rules with no browser dependencies. offline.js uses these and
// tests/offline_core.test.mjs checks them under Node.

export const PREFETCH_LIMIT = 30;
export const MAX_TEMP_COUNT = 36;
export const MAX_TEMP_BYTES = 500 * 1024 * 1024;
export const PREFETCH_CONCURRENCY = 3;
export const DOWNLOAD_CONCURRENCY = 3;
export const MAX_TRANSIENT_RETRIES = 2;

// Pick the tracks that still need a temporary copy. The current song comes
// first, then queue order. Downloaded and cached songs are skipped and do not
// use the 30-song upcoming slot.
export function selectPrefetchTracks({ current = null, upcoming = [], downloaded = new Set(), cached = new Set(), blocked = new Set(), limit = PREFETCH_LIMIT } = {}) {
  const out = [];
  const seen = new Set();
  const pick = (track) => {
    if (!track || !track.id || seen.has(track.id)) return;
    seen.add(track.id);
    if (downloaded.has(track.id) || cached.has(track.id) || blocked.has(track.id)) return;
    out.push(track);
  };
  pick(current);
  let upcomingAdded = 0;
  const upcomingLimit = Math.max(0, limit);
  for (const track of upcoming) {
    if (!track || !track.id) continue;
    if (seen.has(track.id)) continue;
    seen.add(track.id);
    if (downloaded.has(track.id) || cached.has(track.id) || blocked.has(track.id)) continue;
    if (upcomingAdded >= upcomingLimit) break;
    out.push(track);
    upcomingAdded += 1;
  }
  return out;
}

// Choose temporary entries to delete. Permanent downloads live in another
// store and are never passed in. Protected songs (current and upcoming) are
// never deleted.
export function planPrune({ items = [], protectedIds = new Set(), maxCount = MAX_TEMP_COUNT, maxBytes = MAX_TEMP_BYTES } = {}) {
  const safe = items
    .filter((item) => item && item.id && !protectedIds.has(item.id))
    .sort((a, b) => (a.savedAt || 0) - (b.savedAt || 0));
  let count = items.length;
  let bytes = items.reduce((sum, item) => sum + (Number(item.size) || 0), 0);
  const remove = [];
  for (const item of safe) {
    if (count <= maxCount && bytes <= maxBytes) break;
    remove.push(item.id);
    count -= 1;
    bytes -= Number(item.size) || 0;
  }
  return remove;
}

export function parseContentRange(header) {
  const text = String(header || '').trim();
  const match = /^bytes\s+(\d+)-(\d+)\/(\d+|\*)$/i.exec(text);
  if (!match) return null;
  const start = Number(match[1]);
  const end = Number(match[2]);
  const total = match[3] === '*' ? 0 : Number(match[3]);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
  return { start, end, total };
}

export function isTransientStatus(status) {
  const code = Number(status) || 0;
  return code === 0 || code === 408 || code === 425 || code === 429 || code === 500 || code === 502 || code === 503 || code === 504;
}

export function transientRetryable(status) {
  const code = Number(status) || 0;
  return code === 0 || code === 408 || code === 425 || code === 429 || code === 500 || code === 502 || code === 503 || code === 504;
}

export function backoffMs(attempt) {
  const step = Math.max(0, Number(attempt) || 0);
  return Math.min(4000, 500 * Math.pow(2, step));
}

export function isValidAudioBlob(blob) {
  if (!blob || typeof blob.size !== 'number' || blob.size <= 0) return false;
  const type = String(blob.type || '').toLowerCase();
  return !type || type.startsWith('audio/') || type === 'application/octet-stream';
}

// Small priority queue with a hard concurrency limit and one job per key.
export class DownloadScheduler {
  constructor({ concurrency = DOWNLOAD_CONCURRENCY, runner } = {}) {
    this.concurrency = Math.max(1, Number(concurrency) || 1);
    this.runner = runner;
    this.active = new Map();
    this.queue = [];
    this.seq = 0;
  }

  has(key) {
    return this.active.has(key) || this.queue.some((job) => job.key === key);
  }

  size() {
    return this.active.size + this.queue.length;
  }

  enqueue(key, payload, { priority = 0, front = false } = {}) {
    if (this.has(key)) return false;
    const job = { key, payload, priority, seq: ++this.seq };
    if (front) this.queue.unshift(job);
    else this.queue.push(job);
    this.sort();
    this.pump();
    return true;
  }

  sort() {
    this.queue.sort((a, b) => (b.priority - a.priority) || (a.seq - b.seq));
  }

  remove(keys) {
    const drop = keys instanceof Set ? keys : new Set(keys);
    this.queue = this.queue.filter((job) => !drop.has(job.key));
  }

  cancel(key) {
    this.remove([key]);
  }

  cancelAll() {
    this.queue = [];
  }

  pump() {
    this.sort();
    while (this.active.size < this.concurrency && this.queue.length) {
      const job = this.queue.shift();
      if (this.active.has(job.key)) continue;
      let result;
      try {
        result = Promise.resolve(this.runner(job.payload, job.key));
      } catch (error) {
        result = Promise.reject(error);
      }
      const tracked = result.catch(() => undefined).then(() => {
        if (this.active.get(job.key) === tracked) this.active.delete(job.key);
        this.pump();
      });
      this.active.set(job.key, tracked);
    }
  }
}
