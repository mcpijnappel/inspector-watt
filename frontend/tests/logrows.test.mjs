// The log on the time axis (lib/logrows.ts): what says the same, which lines get a row, and where a row's text goes.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { between, dotsOf, labelAt, logRows, MAX_ROWS, nearestLine, placesFor, sayOf, sharedText, startsPhase, toneOf } from '../src/lib/logrows.ts';

let seq = 0;
const at = (x, text, more = {}) => ({ x, text, seq: seq++, source: 'uart', ...more });
const lost = (a, end) => at(a, '', { gap: { end, reason: 'the adapter was away' } });
const texts = (r) => r.rows.map((x) => x.text);
const ctx = (a, b, more = {}) => ({ a, b, limit: MAX_ROWS, ...more });

/** A wake like a real one: a burst at the boot, then a few lines far apart. */
function wake(t, n, skip = () => false) {
  const out = [];
  for (let i = 0; i < 40; i++) out.push(at(t + 0.1 + i * 0.005, `[I] boot: step ${String.fromCharCode(97 + (i % 26))}${i > 25 ? 'x' : ''} ready`));
  out.push(at(t + 0.31, '[W] sense: probe 2 slow'), at(t + 2, `[I] sense: moisture ${40 + n} %`), at(t + 4, `[I] wifi: address in ${600 + n} ms`),
    at(t + 6, '[I] mqtt: all received'), at(t + 7, `[I] app: sleep ${290 + n} s`));
  return out.filter((l) => !skip(l.text));
}

// what says the same
test('lines that differ in their numbers only say the same', () => {
  const key = (t) => sayOf({ text: t }).key;
  assert.equal(key('[I] boot: wake 4, timer'), key('[I] boot: wake 12, timer'));
  assert.equal(key('battery 3.71 V'), key('battery 4 V'));
  assert.equal(key('load:0x40375000,len:0x1f'), key('load:0x4,len:0xffff'));
  assert.equal(key('mac 0A:1b:2C:3d:4E:5f'), key('mac AA:BB:CC:DD:EE:FF'));
  assert.equal(key('time 2026-01-02 03:04:05'), key('time 2026-11-12 13:14:15'));
  assert.notEqual(key('[I] wifi: on'), key('[W] wifi: on'), 'another level is another message');
  assert.notEqual(key('[I] wifi: on'), key('[I] wifi: off'));
});

test('a shared row shows # only where the numbers differ', () => {
  const t = (...s) => sharedText(s.map((text) => ({ text })));
  assert.equal(t('[I] app: firmware 1.4.2', '[I] app: firmware 1.4.2'), 'app: firmware 1.4.2');
  assert.equal(t('[I] boot: wake 1, timer', '[I] boot: wake 2, timer'), 'boot: wake #, timer');
  assert.equal(t('I2C bus 0: 3 devices', 'I2C bus 0: 4 devices'), 'I2C bus 0: # devices');
  assert.equal(t('no numbers'), 'no numbers');
});

// which lines get a row
test('a few lines: a row each, in order of time, only what is in view', () => {
  const r = logRows([at(0.5, 'early'), at(1, 'a'), at(2, '[W] b'), at(3, 'a'), at(9, 'late')], ctx(1, 5));
  assert.equal(r.mode, 'each');
  assert.deepEqual(texts(r), ['a', 'b', 'a']);
  assert.deepEqual(r.rows.map((x) => x.mark), ['', 'W', '']);
  assert.deepEqual([r.rest.length, r.more], [0, 0]);
});

test('a burst: the telling lines have rows, the others are ticks, and no line is lost', () => {
  const lines = wake(1, 0);
  const r = logRows(lines, ctx(0, 9, { starts: [1.1] }));
  assert.equal(r.mode, 'telling');
  assert.equal(r.rows.length, MAX_ROWS);
  for (const t of ['boot: step a ready', 'sense: probe 2 slow', 'sense: moisture 40 %', 'wifi: address in 600 ms', 'mqtt: all received', 'app: sleep 290 s']) assert.ok(texts(r).includes(t), t);
  assert.equal(r.more, lines.length - MAX_ROWS);
  assert.equal(r.rest.length + r.rows.reduce((n, x) => n + x.lines.length, 0), lines.length);
  const x = r.rows.map((q) => q.lines[0].x);
  assert.deepEqual(x, [...x].sort((p, q) => p - q));
});

test('a line that starts a phase and the selected line have a row', () => {
  const lines = wake(1, 0);
  const sel = lines[20];
  const r = logRows(lines, ctx(0, 9, { phase: startsPhase([{ match: 'contains', pattern: 'step h' }]), selected: sel }));
  assert.ok(texts(r).includes('boot: step h ready'));
  assert.ok(r.rows.some((x) => x.lines.includes(sel)));
  assert.equal(r.rows.length, MAX_ROWS);
});

test('warnings go first, but never take all the rows', () => {
  const lines = Array.from({ length: 60 }, (_, i) => at(i / 10, `[E] fault ${'abcdefghijklmnopqrstuvwxyz'[i % 26]}${'xyz'[i % 3]}`)).concat(at(8, 'calm one'), at(9, 'calm two'));
  const r = logRows(lines, ctx(0, 10));
  assert.ok(texts(r).includes('calm one') && texts(r).includes('calm two'));
  assert.equal(r.rows.length, MAX_ROWS);
  const loud = logRows(lines.slice(0, 60), ctx(0, 10));
  assert.equal(loud.rows.length, MAX_ROWS, 'with nothing else they may have them all');
});

test('the same line again and again at one moment is one row', () => {
  const lines = [...wake(1, 0), ...Array.from({ length: 6 }, (_, i) => at(8 + i / 1000, '[E] sensor away'))].sort((p, q) => p.x - q.x);
  const r = logRows(lines, ctx(0, 9));
  assert.equal(r.rows.find((x) => x.text === 'sensor away').lines.length, 6);
});

test('open: every line has a row, up to a limit', () => {
  const r = logRows(wake(1, 0), ctx(0, 9, { open: true }));
  assert.deepEqual([r.rows.length, r.rest.length, r.more], [45, 0, 0]);
  const many = logRows(Array.from({ length: 2000 }, (_, i) => at(i / 100, `line ${'abcdefghij'[i % 10]}${'abcdefghij'[(i / 10 | 0) % 10]}${'abcdefghij'[(i / 100 | 0) % 10]}${'ab'[(i / 1000) | 0]}`)), ctx(0, 20, { open: true }));
  assert.ok(many.rows.length <= 200);
  assert.equal(many.more, 2000 - many.rows.length);
});

test('zoomed out: lines that say the same share a row, what is wrong on top, the rest as in a wake', () => {
  const starts = Array.from({ length: 12 }, (_, i) => i * 300);
  const lines = starts.flatMap((t, i) => wake(t, i));
  const wakes = starts.map((a) => ({ a, b: a + 300 }));
  const r = logRows(lines, ctx(0, 3600, { starts, wakes }));
  assert.equal(r.mode, 'shared');
  assert.equal(r.rows.length, MAX_ROWS);
  assert.equal(texts(r)[0], 'sense: probe 2 slow');
  assert.ok(texts(r).indexOf('sense: moisture # %') < texts(r).indexOf('app: sleep # s'));
  assert.ok(r.rows.every((x) => x.lines.length === 12 && !x.missing.length));
  assert.equal(r.more, 45 - MAX_ROWS);
});

test('a ring where a message did not come: only for one that comes in most wakes, and with the log intact', () => {
  const starts = Array.from({ length: 12 }, (_, i) => i * 300);
  const wakes = starts.map((a) => ({ a, b: a + 300 }));
  const skip = (i) => (t) => (i === 6 && t.includes('all received')) || (i > 1 && t.includes('moisture'));
  const lines = starts.flatMap((t, i) => wake(t, i, skip(i)));
  const find = (r, t) => r.rows.find((x) => x.text.startsWith(t));
  const r = logRows(lines, ctx(0, 3600, { starts, wakes }));
  assert.deepEqual(find(r, 'mqtt: all received').missing, [1806]);
  assert.deepEqual(find(r, 'sense: moisture')?.missing ?? [], [], 'it came twice: nothing was expected');
  const withGap = [...lines, lost(1900, 1950)].sort((p, q) => p.x - q.x);
  const g = logRows(withGap, ctx(0, 3600, { starts, wakes }));
  assert.deepEqual(find(g, 'mqtt: all received').missing, []);
  assert.deepEqual(logRows(lines, ctx(0, 3600, { starts })).rows.flatMap((x) => x.missing), [], 'no wakes known');
});

test('a lost stretch has a row of its own, also when it began before the view', () => {
  const r = logRows([lost(-5, 1), at(2, 'a'), lost(3, 4)], ctx(0, 5));
  assert.deepEqual(r.rows.map((x) => !!x.gap), [true, false, true]);
  assert.equal(logRows([lost(-5, -1), at(2, 'a')], ctx(0, 5)).rows.length, 1);
});

test('an unexpected reset counts as an error', () => {
  const r = logRows([at(1, 'rst: panic'), at(2, 'a')], ctx(0, 5, { alerts: [1.001] }));
  assert.deepEqual([r.rows[0].tone, r.rows[0].mark], ['E', '⚠']);
});

test('on Live the shared rows do not come and go at the edge', () => {
  // half of the lines come back
  const lines = [...Array.from({ length: 8 }, (_, i) => at(i, `[I] tick ${i}`)), ...Array.from({ length: 12 }, (_, i) => at(8 + i / 10, `once ${'abcdefghijkl'[i]}`))];
  assert.equal(logRows(lines, ctx(0, 10)).mode, 'telling');
  assert.equal(logRows(lines, ctx(0, 10, { was: 'shared' })).mode, 'shared');
});

test('no lines, and lines without a moment', () => {
  assert.deepEqual(logRows([], ctx(0, 5)), { mode: 'each', rows: [], rest: [], more: 0 });
  assert.equal(logRows([at(null, 'when?')], ctx(0, 5)).rows.length, 0);
});

test('20 000 lines are sorted out fast enough to zoom', () => {
  const starts = Array.from({ length: 450 }, (_, i) => i * 100);
  const lines = starts.flatMap((t, i) => wake(t, i));
  logRows(lines, ctx(0, 45000, { starts }));
  const t0 = performance.now();
  logRows(lines, ctx(0, 45000, { starts, wakes: starts.map((a) => ({ a, b: a + 100 })) }));
  assert.ok(performance.now() - t0 < 500, `${performance.now() - t0} ms`);
});

// where it goes
test('dots closer than a dot are one', () => {
  const d = dotsOf([at(0, 'a'), at(1, 'a'), at(5, 'a')], (t) => t * 5, 9);
  assert.deepEqual(d.map((x) => [x.px, x.lines.length]), [[0, 2], [25, 1]]);
});

test('a label goes after its dot, before it at the right side, and is cut where neither fits', () => {
  assert.deepEqual(labelAt(100, 200, 1000), { left: 108, width: 200, side: 'right' });
  assert.deepEqual(labelAt(900, 200, 1000), { left: 692, width: 200, side: 'left' });
  assert.deepEqual(labelAt(100, 5000, 1000), { left: 108, width: 892, side: 'right' });
  assert.deepEqual(labelAt(900, 5000, 1000), { left: 0, width: 892, side: 'left' });
  for (let px = 0; px <= 300; px += 10) for (const w of [20, 150, 290, 900]) {
    const l = labelAt(px, w, 300);
    assert.ok(l.left >= 0 && l.left + l.width <= 300, `${px} ${w}`);
  }
  assert.deepEqual(labelAt(950, 2000, 1000, 48), { left: 48, width: 894, side: 'left' }, 'sliding: the first words stay in view');
});

test('Live: a row keeps its place, a new one goes under the newest and starts at the top again', () => {
  const go = (ids, was, says = (id) => id) => placesFor(ids.map((id) => ({ id, key: says(id) })), was, 4);
  const places = (p, ids) => ids.map((k) => p.get(k).place);
  let p = go(['a', 'b', 'c'], new Map());
  assert.deepEqual(places(p, ['a', 'b', 'c']), [0, 1, 2]);
  p = go(['b', 'c', 'd'], p);
  assert.deepEqual(places(p, ['b', 'c', 'd']), [1, 2, 3]);
  p = go(['c', 'd', 'e'], p);
  assert.deepEqual(places(p, ['c', 'd', 'e']), [2, 3, 0]);
  const all = go(['a', 'b', 'c', 'd', 'e', 'f'], p);
  assert.equal(new Set([...all.values()].map((x) => x.place)).size, 6);
  // the lines c, d and e get shared rows: what they say stays where it was
  const shared = go(['says e', 'says new', 'says c', 'says d'], p, (id) => id.replace('says ', ''));
  assert.deepEqual(places(shared, ['says c', 'says d', 'says e', 'says new']), [2, 3, 0, 1]);
});

test('the lines between two moments, and the closest one', () => {
  const lines = [at(1, 'a'), at(2, 'b'), at(2, 'c'), at(4, 'd')];
  assert.deepEqual(between(lines, 2, 4), [1, 3]);
  assert.deepEqual(between(lines, 0, 9), [0, 4]);
  assert.equal(nearestLine(lines, 3.5).text, 'd');
  assert.equal(nearestLine([lost(1, 2)], 1), null);
});

test('rules: text, a Python regex, and one this browser cannot read', () => {
  const f = startsPhase([{ match: 'contains', pattern: 'wifi: connect' }, { match: 'regex', pattern: '(?i)SLEEP \\d+' }, { match: 'regex', pattern: '(' }, { match: 'contains', pattern: '' }]);
  assert.deepEqual(['[I] wifi: connect, ch 6', 'app: sleep 295 s', 'boot'].map(f), [true, true, false]);
  assert.deepEqual(['[E] a', 'W (12) b', '[I] c', 'd'].map((text) => toneOf({ text })), ['E', 'W', '', '']);
});
