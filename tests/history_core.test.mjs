// Run with: node --test tests/history_core.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  HISTORY_WINDOW, pickHistorySeeds, mixRadioResults, shuffleTracks, buildHistoryQueue,
} from '../musify/static/js/history-core.js';

const track = (n) => ({ id: `t${n}`, title: `Song ${n}` });
const range = (count, start = 0) => Array.from({ length: count }, (_, i) => track(start + i));

test('uses only the last 20 listened songs as the history window', () => {
  const recent = range(35);
  const seeds = pickHistorySeeds(recent, new Set(), 4);
  assert.equal(seeds.length, 4);
  assert.deepEqual(seeds.map((t) => t.id), ['t0', 't6', 't13', 't19']);
  assert.equal(seeds.some((t) => t.id === 't20'), false);
  assert.equal(HISTORY_WINDOW, 20);
});

test('seeds spread across the recent window and avoid used seeds', () => {
  const recent = range(20);
  const used = new Set(['t0', 't19']);
  const seeds = pickHistorySeeds(recent, used, 4);
  assert.equal(seeds.length, 4);
  assert.equal(seeds.some((t) => used.has(t.id)), false);
  assert.equal(seeds[0].id, 't1');
});

test('reuses the window when every recent song was already a seed', () => {
  const recent = range(5);
  const used = new Set(recent.map((t) => t.id));
  const seeds = pickHistorySeeds(recent, used, 3);
  assert.equal(seeds.length, 3);
  assert.deepEqual(seeds.map((t) => t.id), ['t0', 't2', 't4']);
});

test('mixes radio lists in turns and removes duplicates and excluded songs', () => {
  const lists = [
    [track(1), track(2), track(3)],
    [track(2), track(4), track(5)],
  ];
  const mixed = mixRadioResults(lists, { exclude: new Set(['t3']), limit: 10 });
  assert.deepEqual(mixed.map((t) => t.id), ['t1', 't2', 't4', 't5']);
});

test('fills a weak recommendation list with songs from the recent history', () => {
  const recent = range(20);
  const exclude = new Set(['t0', 't1']);
  const queue = buildHistoryQueue({
    recent,
    radioLists: [[track(100)]],
    exclude,
    limit: 20,
    rng: () => 0.999,
  });
  assert.equal(queue[0].id, 't100');
  assert.equal(queue.length, 8);
  assert.equal(queue.some((t) => t.id === 't0' || t.id === 't1'), false);
  assert.equal(new Set(queue.map((t) => t.id)).size, queue.length);
});

test('falls back to the last 20 songs shuffled when radio has no results', () => {
  const recent = range(25);
  const queue = buildHistoryQueue({ recent, radioLists: [], exclude: new Set(['t0']), limit: 20, rng: () => 0.5 });
  assert.equal(queue.length, 19);
  assert.equal(queue.some((t) => t.id === 't0'), false);
  assert.equal(queue.some((t) => t.id === 't20'), false);
  assert.equal(new Set(queue.map((t) => t.id)).size, 19);
});

test('shuffleTracks keeps every song once', () => {
  const list = range(10);
  const shuffled = shuffleTracks(list, () => 0.3);
  assert.equal(shuffled.length, 10);
  assert.deepEqual(new Set(shuffled.map((t) => t.id)), new Set(list.map((t) => t.id)));
});
