// The Overview's words and blocks (lib/days.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ampWords, awakeNote, barDays, blocks, comparable, dayWords, everyWords, fit, GAP, lifeWords, newerShort, newerWords, pct, sleptWords, standIn, waitingRows } from '../src/lib/days.ts';

const say = (w) => `${w.value} ${w.unit}`.trim();

test('days on a charge, from minutes to years', () => {
  const words = [[null, '–'], [0, '–'], [NaN, '–'], [0.02, '29 minutes'], [1 / 24, '1 hour'], [0.5, '12 hours'], [1.9, '46 hours'], [2, '2 days'], [4.62, '4.6 days'],
    [103.2, '103 days'], [999.4, '999 days'], [999.6, '2.7 years'], [1132, '3.1 years'], [4000, '10+ years'], [1e9, '10+ years']];
  for (const [d, w] of words) assert.equal(say(lifeWords(d)), w, String(d));
});

test('past the cap every bar is as long', () => {
  assert.equal(barDays(103), 103);
  assert.equal(barDays(1e6), barDays(1e9));
});

test('a current as a number and its unit', () => {
  assert.deepEqual(ampWords(808e-6), { value: '808', unit: 'µA' });
  assert.deepEqual(ampWords(0.0445), { value: '44.5', unit: 'mA' });
  assert.deepEqual(ampWords(null), { value: '–', unit: '' });
});

test('how often it wakes', () => {
  const words = [[4.9999, '5 s'], [12.45, '12 s'], [59.9, '1 min'], [90, '1.5 min'], [303, '5 min'], [3600, '1 hour'], [10800, '3 hours'], [86400, '1 day'], [604800, '7 days']];
  for (const [s, w] of words) assert.equal(everyWords(s), w, String(s));
});

test('the day it was measured, by the calendar', () => {
  const now = new Date(2027, 0, 2, 0, 30);
  assert.equal(dayWords(new Date(2027, 0, 2, 0, 5).toISOString(), now), 'today');
  assert.equal(dayWords(new Date(2027, 0, 1, 23, 50).toISOString(), now), 'yesterday');
  assert.equal(dayWords(new Date(2026, 11, 30, 12).toISOString(), now), '30 Dec 2026');
  assert.equal(dayWords(new Date(2027, 0, 2, 12).toISOString(), new Date(2027, 4, 1)), '2 Jan');
});

test('percentages keep a decimal while they are small', () => {
  assert.deepEqual([0.893, 0.0996, 0.054, 0.01, 0.0001].map(pct), ['89', '10', '5.4', '1.0', '<0.1']);
});

const shares = (...v) => v.map((share, i) => ({ key: String(i), share }));
const area = (r) => r.w * r.h;

test('the biggest at the left over the full height, the rest stacked next to it', () => {
  const [a, b, c, d] = blocks(shares(0.891, 0.054, 0.045, 0.01), 853, 470);
  assert.deepEqual([a.x, a.y, a.h], [0, 0, 470]);
  assert.ok(a.w > 750 && a.w < 765, String(a.w));
  for (const r of [b, c, d]) assert.deepEqual([r.x, r.w], [a.w + GAP, 853 - a.w - GAP]);
  assert.ok(b.y < c.y && c.y < d.y && d.y + d.h === 470);
});

test('on a phone: the biggest on top, the rest in a row below', () => {
  const [a, b, c] = blocks(shares(0.9, 0.06, 0.04), 328, 330, 'y');
  assert.deepEqual([a.x, a.y, a.w], [0, 0, 328]);
  assert.equal(b.y, c.y);
  assert.equal(c.x + c.w, 328);
});

test('any shares: inside the box, no overlap, as big as their share', () => {
  for (const v of [[1], [0.5, 0.5], [0.4, 0.3, 0.2, 0.1], [0.97, 0.01, 0.01, 0.01], [0.999, 0.001], [0.2, 0.2, 0.2, 0.2, 0.1, 0.1], [3, 2, 1]])
    for (const [w, h] of [[853, 470], [328, 330], [500, 470]])
      for (const first of ['x', 'y']) {
        const rs = blocks(shares(...v), w, h, first);
        const where = JSON.stringify({ v, w, h, first, rs });
        const total = v.reduce((a, b) => a + b);
        for (const r of rs) {
          assert.ok(r.x >= 0 && r.y >= 0 && r.w >= 6 && r.h >= 6 && r.x + r.w <= w && r.y + r.h <= h, where);
          assert.ok(Math.abs(area(r) / (w * h) - v[r.key] / total) < 0.035, where);
          for (const q of rs) assert.ok(q === r || r.x >= q.x + q.w || q.x >= r.x + r.w || r.y >= q.y + q.h || q.y >= r.y + r.h, where);
        }
      }
});

test('nothing used any charge: no blocks', () => assert.deepEqual(blocks(shares(0, 0), 800, 400), []));

test('a name goes in only where it fits', () => {
  assert.equal(fit('Upload', { w: 757, h: 470 }), 'big');
  assert.equal(fit('Boot', { w: 92, h: 228 }), 'small');
  assert.equal(fit('Sleep', { w: 104, h: 40 }), 'row');
  assert.equal(fit('WiFi connect', { w: 60, h: 300 }), 'none');
  assert.equal(fit('Upload', { w: 328, h: 292 }, 30), 'big');
  assert.equal(fit('Boot', { w: 150, h: 28 }), 'row');
});

test('a session without sleep says so, and how much it slept', () => {
  assert.equal(sleptWords(0, 3), 'never slept');
  assert.equal(sleptWords(1, 20), 'slept in only 1 of 20 wakes');
  assert.equal(awakeNote({ slept: false, sleep_wakes: 0, wakes: 1 }), "The board never slept in this session, so this is for a board that's awake.");
  assert.equal(awakeNote({ slept: false, sleep_wakes: 1, wakes: 20 }), "The board slept in only 1 of 20 wakes in this session, so this is for a board that's mostly awake.");
  for (const slept of [true, null]) assert.equal(awakeNote({ slept, sleep_wakes: null, wakes: null }), null);
});

test('why a newer session does not count', () => {
  const says = [[{ why: 'running' }, 'is recording now.', 'recording now'], [{ why: 'no_current' }, 'is newer, but has no current.', 'without current'],
    [{ why: 'no_wake' }, 'is newer, but has no complete wake.', 'without a complete wake'],
    [{ why: 'no_sleep', wakes: 3, sleep_wakes: 0 }, 'is newer, but the board never slept in it.', 'never slept'],
    [{ why: 'no_sleep', wakes: 20, sleep_wakes: 1 }, 'is newer, but the board slept in only 1 of 20 wakes in it.', 'slept in only 1 of 20 wakes'],
    [{ why: 'pinned' }, 'is newer.', '']];
  for (const [n, long, short] of says) assert.deepEqual([newerWords(n), newerShort(n)], [long, short]);
});

test('only versions that slept get a bar, unless none did', () => {
  const v = (...slept) => slept.map((s, i) => ({ version: String(i), slept: s }));
  const names = (l) => comparable(l).map((x) => x.version);
  assert.deepEqual(names(v(true, false, true, null)), ['0', '2']);
  assert.deepEqual(names(v(false, false)), ['0', '1']);
  assert.deepEqual(names(v(null, null)), ['0', '1']);
});

const board = (id, sessions, measured) => ({ id, name: `Board ${id}`, type: { name: 'C6' }, on_bench: id === 2, firmware: null, sessions, measured });

test('room for a headline only when a session measured a current', () => {
  assert.equal(standIn([], 1000), null);
  assert.equal(standIn([board(1, 0, 0), board(2, 3, 0)], 1000), null); // three sessions, none with a current
  assert.notEqual(standIn([board(1, 0, 0), board(2, 3, 1)], 1000), null);
});

test('the stand-in has the parts the headline will have', () => {
  const one = standIn([board(1, 1, 1), board(2, 0, 0)], 1000);
  // one session: no newer one, nothing else to pick, no switch
  assert.deepEqual([one.row.newer, one.sessions.length, one.names.length, one.row.session.options.length], [null, 0, 1, 3]);
  const more = standIn([board(1, 5, 4), board(2, 2, 1)], null);
  // no battery: no what-if, the saved sizes stand there
  assert.deepEqual([more.row.newer.why, more.sessions.length, more.names.map((n) => n.name), more.row.session.options.length], ['no_wake', 2, ['Board 1', 'Board 2'], 1]);
  assert.equal(more.overview.capacity_mah, null);
  // its picker lists its own sessions only (DaysHead goes by the controller)
  assert.ok(more.sessions.every((s) => s.controller_id === more.row.id && s.charge_c != null && s.status !== 'running'));
});

test('the controllers before their numbers: names, and nothing said about sessions', () => {
  const [a, b] = waitingRows([board(1, 0, 0), board(2, 3, 1)]);
  assert.deepEqual([a.name, a.type, a.on_bench, a.session, a.newer], ['Board 1', 'C6', false, null, null]);
  assert.deepEqual([b.id, b.on_bench, b.sessions, b.session], [2, true, 3, null]);
});
