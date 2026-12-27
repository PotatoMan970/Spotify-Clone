// Run with: node --test tests/offline_core.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  PREFETCH_LIMIT, DownloadScheduler, selectPrefetchTracks, planPrune,
  parseContentRange, transientRetryable, backoffMs, isValidAudioBlob,
} from '../musify/static/js/offline-core.js';

const track = (n) => ({ id: `t${n}`, title: `Song ${n}` });
const range = (count, start = 0) => Array.from({ length: count }, (_, i) => track(start + i));

test('prefetches up to 30 upcoming songs in queue order', () => {
  const upcoming = range(45, 1);
  const picked = selectPrefetchTracks({ current: track(0), upcoming, downloaded: new Set(), cached: new Set() });
  assert.equal(picked.length, 31); // current song plus 30 upcoming
  assert.deepEqual(picked.slice(0, 4).map((t) => t.id), ['t0', 't1', 't2', 't3']);
  assert.equal(picked.filter((t) => t.id !== 't0').length, PREFETCH_LIMIT);
});

test('skips permanent downloads and temporary cached tracks', () => {
  const upcoming = range(40, 1);
  const downloaded = new Set(['t1', 't4']);
  const cached = new Set(['t2']);
  const picked = selectPrefetchTracks({ current: track(0), upcoming, downloaded, cached });
  assert.equal(picked.some((t) => ['t1', 't2', 't4'].includes(t.id)), false);
  assert.equal(picked.filter((t) => t.id !== 't0').length, 30);
  assert.equal(picked[1].id, 't3');
});

test('does not look outside the upcoming queue and handles short queues', () => {
  const upcoming = range(5, 1);
  const picked = selectPrefetchTracks({ current: track(0), upcoming, downloaded: new Set(['t2']), cached: new Set() });
  assert.deepEqual(picked.map((t) => t.id), ['t0', 't1', 't3', 't4', 't5']);
});

test('skips the current song when it is already downloaded or cached', () => {
  const picked = selectPrefetchTracks({ current: track(0), upcoming: range(2, 1), downloaded: new Set(['t0']), cached: new Set() });
  assert.deepEqual(picked.map((t) => t.id), ['t1', 't2']);
  const cachedPick = selectPrefetchTracks({ current: track(0), upcoming: range(2, 1), downloaded: new Set(), cached: new Set(['t0']) });
  assert.deepEqual(cachedPick.map((t) => t.id), ['t1', 't2']);
});

test('follows shuffled queue order and respects repeats passed in order', () => {
  const upcoming = [track(7), track(2), track(9), track(4)];
  const picked = selectPrefetchTracks({ current: track(1), upcoming, downloaded: new Set(), cached: new Set() });
  assert.deepEqual(picked.map((t) => t.id), ['t1', 't7', 't2', 't9', 't4']);
});

test('skips blocked tracks and does not fill beyond the queue', () => {
  const picked = selectPrefetchTracks({ current: track(0), upcoming: [track(1), track(2), track(3)], blocked: new Set(['t2']) });
  assert.deepEqual(picked.map((t) => t.id), ['t0', 't1', 't3']);
});

test('does not propose duplicate tracks', () => {
  const picked = selectPrefetchTracks({ current: track(1), upcoming: [track(1), track(2), track(2), track(3)] });
  assert.deepEqual(picked.map((t) => t.id), ['t1', 't2', 't3']);
});

test('prune keeps recent protected tracks and removes old extras', () => {
  const items = Array.from({ length: 5 }, (_, i) => ({ id: `c${i}`, size: 10, savedAt: i }));
  const remove = planPrune({ items, protectedIds: new Set(['c0']), maxCount: 3, maxBytes: 1000 });
  assert.deepEqual(remove, ['c1', 'c2']);
});

test('prune removes unprotected tracks when bytes exceed the limit', () => {
  const items = [
    { id: 'a', size: 60, savedAt: 1 },
    { id: 'b', size: 60, savedAt: 2 },
    { id: 'c', size: 60, savedAt: 3 },
  ];
  const remove = planPrune({ items, protectedIds: new Set(['a']), maxCount: 10, maxBytes: 130 });
  assert.deepEqual(remove, ['b']);
});

test('parseContentRange parses resume offsets', () => {
  assert.deepEqual(parseContentRange('bytes 100-199/500'), { start: 100, end: 199, total: 500 });
  assert.equal(parseContentRange('bytes */500'), null);
});

test('transient failures retry with backoff, permanent ones do not', () => {
  assert.equal(transientRetryable(503), true);
  assert.equal(transientRetryable(429), true);
  assert.equal(transientRetryable(0), true);
  assert.equal(transientRetryable(404), false);
  assert.equal(transientRetryable(403), false);
  assert.equal(backoffMs(0), 500);
  assert.equal(backoffMs(1), 1000);
  assert.ok(backoffMs(10) <= 4000);
});

test('audio validation rejects empty and non-audio blobs', () => {
  assert.equal(isValidAudioBlob(new Blob(['x'], { type: 'audio/mp4' })), true);
  assert.equal(isValidAudioBlob(new Blob([], { type: 'audio/mp4' })), false);
  assert.equal(isValidAudioBlob(new Blob(['<html>'], { type: 'text/html' })), false);
});

test('scheduler enforces concurrency, priority, dedupe and cancel', async () => {
  const started = [];
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const scheduler = new DownloadScheduler({
    concurrency: 2,
    runner: async (payload, key) => {
      started.push(key);
      await gate;
      return payload;
    },
  });
  assert.equal(scheduler.enqueue('low', 1, { priority: 0 }), true);
  assert.equal(scheduler.enqueue('low', 1, { priority: 0 }), false);
  scheduler.enqueue('high', 1, { priority: 5 });
  scheduler.enqueue('mid', 1, { priority: 3 });
  assert.equal(scheduler.active.size, 2);
  assert.equal(scheduler.queue.length, 1);
  scheduler.cancel('mid');
  release();
  await new Promise((resolve) => setTimeout(resolve, 5));
  assert.deepEqual(started, ['low', 'high']);
});
