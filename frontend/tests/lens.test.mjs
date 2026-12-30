// The magnifying glass over the current line (lib/lens.ts): where it sits, what it loads, what it shows and says.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { decimals, Details, fromTrace, fromWindow, glassAt, LIFT, lensNote, lensTime, nearestValue, pill, R, R_TOUCH, secondsPerPx, shown, valueAt, windowOf } from '../src/lib/lens.ts';

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) <= eps, `${a} ≉ ${b}`);
/** 10 s on 1000 px, 72 px of axis in front, 12 behind. */
const VIEW = { min: 20, max: 30, left: 72, top: 8, width: 1000, height: 360, outer: { width: 1084, height: 420 } };
const line = (x, avg) => ({ x, avg, mn: avg, mx: avg });

// where
test('the moment under the pointer is in the middle of the glass', () => {
  const g = glassAt(VIEW, 572, 200, false);
  assert.deepEqual([g.t, g.cx, g.cy, g.r, g.apart], [25, 572, 200, R, false]);
  near(secondsPerPx(VIEW), 0.01);
});

test('three times larger: the glass covers a third of its width', () => {
  const w = windowOf(VIEW, glassAt(VIEW, 572, 200, false));
  near(w.b - w.a, ((2 * R) / 3) * 0.01);
});

test('it stays inside the chart with its pill, and every moment can still be reached', () => {
  for (const [px, py, t] of [[72, 0, 20], [1072, 420, 30], [-50, -50, 20], [5000, 5000, 30]]) {
    const g = glassAt(VIEW, px, py, false);
    near(g.t, t);
    assert.ok(g.cx - g.r >= 0 && g.cx + g.r <= VIEW.outer.width, `${g.cx}`);
    assert.ok(g.cy - g.r - 12.5 >= 0 && g.cy + g.r <= VIEW.outer.height, `${g.cy}`);
  }
  const right = glassAt(VIEW, 1072, 200, false);
  assert.ok(right.apart && right.x === 1072); // a line on the chart shows where it is
  const w = windowOf(VIEW, right);
  assert.ok(w.b === 30 && w.a < 30); // nothing past what the chart shows
});

test('it sits above a finger, over what is above the chart if it has to', () => {
  const g = glassAt(VIEW, 572, 350, true, 300);
  assert.equal(g.cy, 350 - LIFT - R_TOUCH);
  assert.equal(glassAt(VIEW, 572, 60, true, 300).cy, 60 - LIFT - R_TOUCH);
  assert.equal(glassAt(VIEW, 572, 60, true, 0).cy, R_TOUCH + 16); // but not off the screen
});

// what's in it
test('from the chart until the detail is there', () => {
  const chart = line([0, 1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6, 7]);
  const s = shown(chart, null, { a: 2.5, b: 3.5 });
  assert.deepEqual(s.x, [1, 2, 3, 4]); // and one further on both sides
});

test('missing data is a gap in the glass too', () => {
  const chart = line([0, 1, 2, 3], [1, null, null, 4]);
  const detail = { ...line([0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5], [1, 1, null, null, null, null, 4, 4]), step: 0.5 };
  const s = shown(chart, detail, { a: 0, b: 4 });
  assert.equal(s.avg.filter((v) => v == null).length, 2);
  assert.deepEqual(s.filled, []);
  assert.equal(valueAt(s, 1.7, 0.1), null);
  assert.equal(nearestValue(s, 1.2), 1);
  assert.equal(nearestValue(s, 2.9), 4);
});

test('a few lost samples are a gap, though the chart can’t show it', () => {
  const chart = line([0, 1, 2], [5, 5, 5]);
  const detail = { ...line([0, 0.1, 0.2, 0.3, 0.4], [5, 5, null, null, 5]), step: 0.1 };
  const s = shown(chart, detail, { a: 0, b: 0.5 });
  assert.equal(s.avg.filter((v) => v == null).length, 1);
  assert.equal(valueAt(s, 0.25, 0.01), null);
});

test('samples kept around the wakes only: the rest comes from the chart, and it says so', () => {
  const chart = line([0, 1, 2, 3, 4, 5], [1, 1, 1, 9, 9, 9]);
  const detail = { ...line([3, 3.5, 4, 4.5, 5, 5.5], [9, 9, 9, 9, 9, 9]), step: 0.5 };
  const s = shown(chart, detail, { a: 0, b: 6 });
  assert.ok(s.avg.every((v) => v != null));
  assert.deepEqual(s.filled, [{ a: 0, b: 3 }]);
  assert.match(lensNote({ detail }, s, 1), /averages/);
  assert.equal(lensNote({ detail }, s, 4), '');
});

test('the value is the average over a pixel, so noise doesn’t shake the glass', () => {
  const x = Array.from({ length: 100 }, (_, i) => i / 100);
  const p = line(x, x.map((_, i) => (i % 2 ? 2 : 4)));
  near(valueAt(p, 0.5, 0.2), 3, 0.11);
  assert.equal(valueAt(p, -1, 0.2), null);
  assert.equal(valueAt(p, 5, 0.2), null); // past the end
});

// words
test('the time is as fine as the chart, and rolls over right', () => {
  assert.equal(decimals(0.01), 2);
  assert.equal(lensTime(5.553, 0.01), '5.55 s');
  assert.equal(lensTime(59.96, 0.1), '1:00.0');
  assert.equal(lensTime(119.96, 0.1), '2:00.0');
  assert.equal(lensTime(3725, 4), '1:02:05');
  assert.equal(lensTime(83.4, 0.1), '1:23.4');
  assert.equal(lensTime(0.0012345, 1e-7), '0.00123 s'); // a sample is 10 µs
});

test('the pill and the note', () => {
  assert.equal(pill(808e-6, '5.55 s'), '808 µA · 5.55 s');
  assert.equal(pill(null, '5.55 s'), 'No data · 5.55 s');
  const none = shown(line([], []), null, { a: 0, b: 1 });
  const d = (o) => ({ detail: fromTrace({ tier: '10ms', bucket_s: 0.01, x: [], min: [], max: [], mean: [], ...o }) });
  assert.equal(lensNote(null, none, 0), '');
  assert.equal(lensNote(d({}), none, 0), ''); // zoomed out: 10 ms is detail enough
  assert.equal(lensNote(d({ raw_available: false }), none, 0), 'Only 10 ms averages');
  assert.equal(lensNote(d({ raw_available: false, tier: '1s' }), none, 0), 'Only 1 s averages');
  assert.equal(lensNote(d({ raw_available: false, share: 'away' }), none, 0), 'Share away: 10 ms averages');
  assert.match(lensNote({ detail: null }, none, 0), /didn’t load/);
});

test('the live buffer: every sample, or the lowest, highest and average of a few', () => {
  assert.deepEqual(fromWindow({ generation: 1, start: 100, bin_samples: 1, current: [1, null] }, 0.5), { x: [50, 50.5], mn: [1, null], mx: [1, null], avg: [1, null], step: 0.5 });
  assert.deepEqual(fromWindow({ generation: 1, start: 0, bin_samples: 4, min: [1], max: [3], mean: [2] }, 0.5), { x: [0], mn: [1], mx: [3], avg: [2], step: 2 });
});

// loading
function bench(answer = () => ({ ...line([0], [1]), step: 1 })) {
  const b = { t: 0, timers: [], asked: [], drawn: 0 };
  const clock = {
    now: () => b.t,
    set: (f, ms) => { const o = { f, at: b.t + ms }; b.timers.push(o); return o; },
    clear: (o) => { b.timers = b.timers.filter((x) => x !== o); },
  };
  b.details = new Details((a, z, points, signal) => new Promise((ok, no) => b.asked.push({ a, b: z, points, signal, ok: () => ok(answer(a, z)), no })), () => b.drawn++, clock);
  b.go = (ms) => {
    b.t += ms;
    for (const o of b.timers.filter((x) => x.at <= b.t)) { clock.clear(o); o.f(); }
  };
  b.at = (px, view = VIEW, step = undefined) => {
    const g = glassAt(view, px, 200, false);
    return b.details.at(windowOf(view, g), { a: view.min, b: view.max }, secondsPerPx(view), g.r, step);
  };
  return b;
}
const settle = () => new Promise((r) => setImmediate(r));

test('no request while the mouse moves on, one when it rests, none for what’s there', async () => {
  const b = bench();
  for (let i = 0; i < 5; i++) { assert.equal(b.at(500 + i), null); b.go(16); }
  assert.equal(b.asked.length, 0);
  b.go(100);
  assert.equal(b.asked.length, 1);
  b.at(506);
  b.go(500);
  assert.equal(b.asked.length, 1); // on its way
  b.asked[0].ok();
  await settle();
  assert.equal(b.drawn, 1);
  for (const px of [450, 504, 560]) assert.ok(b.at(px)?.detail);
  b.go(500);
  assert.equal(b.asked.length, 1);
});

test('a mouse that keeps moving asks a few times a second, and an outdated answer is dropped', async () => {
  const b = bench();
  for (let i = 0; i < 60; i++) { b.at(100 + i * 15); b.go(16); }
  assert.ok(b.asked.length >= 2 && b.asked.length <= 5, `${b.asked.length}`);
  assert.ok(b.asked.slice(0, -1).some((q) => q.signal.aborted));
  const old = b.asked.find((q) => q.signal.aborted);
  old.ok();
  await settle();
  assert.equal(b.drawn, 0);
});

test('it asks inside what the chart shows, a point per pixel of the glass, never fewer than the chart has', () => {
  for (const [step, perS] of [[0.01, 300], [1 / 700, 700], [1e-5, 900]]) { // the glass: 300 px a second
    const b = bench();
    b.at(72, VIEW, step);
    b.go(100);
    const q = b.asked[0];
    assert.equal(q.a, 20);
    assert.ok(q.b < 30);
    near(q.points / (q.b - q.a), perS, 2);
  }
});

test('gone: nothing is asked any more; a request that fails isn’t repeated', async () => {
  const b = bench();
  b.at(500);
  b.details.stop();
  b.go(1000);
  assert.equal(b.asked.length, 0);
  b.at(500);
  b.go(100);
  b.asked[0].no(new Error('gone'));
  await settle();
  assert.equal(b.at(500).detail, null);
  b.go(1000);
  assert.equal(b.asked.length, 1);
});

test('new data on the chart: the old detail stays until the new one is in', async () => {
  let n = 0;
  const b = bench(() => ({ ...line([++n], [1]), step: 1 }));
  b.at(500); b.go(100); b.asked[0].ok(); await settle();
  b.details.invalidate();
  assert.deepEqual(b.at(500).detail.x, [1]);
  b.go(100);
  assert.equal(b.asked.length, 2);
  b.asked[1].ok(); await settle();
  assert.deepEqual(b.at(500).detail.x, [2]);
});

test('another zoom needs other detail', async () => {
  const b = bench();
  b.at(500); b.go(100); b.asked[0].ok(); await settle();
  assert.equal(b.at(500, { ...VIEW, min: 24, max: 25 }), null);
});

test('a summary for a wide stretch: asked once more for just what’s in the glass', async () => {
  const b = bench(() => ({ ...line([0], [1]), step: 0.01, only: '10ms' }));
  b.at(500); b.go(100); b.asked[0].ok(); await settle();
  assert.ok(b.at(500).detail); // drawn meanwhile
  b.go(100);
  assert.equal(b.asked.length, 2);
  assert.ok(b.asked[1].b - b.asked[1].a < (b.asked[0].b - b.asked[0].a) / 3);
  b.asked[1].ok(); await settle();
  b.at(500); b.go(1000);
  assert.equal(b.asked.length, 2);
});

test('a share that’s away isn’t asked again', async () => {
  const b = bench(() => ({ ...line([0], [1]), step: 0.01, only: '10ms', away: true }));
  b.at(500); b.go(100); b.asked[0].ok(); await settle();
  b.at(500); b.go(1000);
  assert.equal(b.asked.length, 1);
});
