// Smooth scrolling of the Live chart (lib/smooth.ts): the PC clock mapped to stream time, and where each redraw goes.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LAG_S, slidePx, smoothRange, StreamClock } from '../src/lib/smooth.ts';

const near = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) <= eps, `${a} ≉ ${b}`);

test('nothing to map before the first update', () => {
  const c = new StreamClock();
  assert.equal(c.at(1000), null);
  assert.equal(c.target(), null);
});

test('uneven bursts: the update with the least delay sets the clock, so it runs steadily', () => {
  const c = new StreamClock();
  // stream time = PC time + 100 s; updates every 40 or 80 ms, each 10-50 ms late
  const late = [0.01, 0.05, 0.03, 0.01, 0.04, 0.02];
  let p = 0;
  late.forEach((d, i) => {
    p += i % 2 ? 80 : 40;
    c.update(100 + p / 1000 - d, p);
  });
  near(c.target(), 100 - 0.01);
  near(c.at(p), p / 1000 + 100 - 0.01);
  // between updates it runs with the PC clock
  near(c.at(p + 30) - c.at(p), 0.03, 1e-6);
});

test('a better update eases in instead of jumping; a far-off one snaps', () => {
  const c = new StreamClock(2000, 0.1, 0.5);
  c.update(10, 0);
  near(c.at(0), 10);
  c.update(10.02, 0); // data came 20 ms sooner than thought
  // at most 0.1 s per s: 100 ms later it has moved 10 ms of the 20
  near(c.at(100), 10.1 + 0.01, 1e-9);
  near(c.at(300), 10.3 + 0.02, 1e-9);
  // a new stream: another timeline altogether
  c.update(500, 400);
  near(c.at(400), 500);
});

test('the target forgets updates older than its span', () => {
  const c = new StreamClock(2000);
  c.update(1.0, 0); // a lucky one
  c.update(1.0 + 1 - 0.05, 1000);
  near(c.target(), 1.0);
  c.update(1.0 + 3 - 0.05, 3000);
  near(c.target(), 1.0 - 0.05);
});

test('a stall: the clock keeps going without updates', () => {
  const c = new StreamClock();
  c.update(5, 0);
  near(c.at(1500), 6.5);
});

test('snap and reset', () => {
  const c = new StreamClock(2000, 0.1, 0.5);
  c.update(10, 0);
  c.at(0);
  c.update(10.2, 10); // 0.19 s better: would take ~2 s to ease in
  c.snap(); // a hidden tab came back
  near(c.at(10), 10.2);
  c.reset();
  assert.equal(c.at(20), null);
});

test('each redraw puts every moment on the same pixel column, a whole number of pixels on', () => {
  const show = 10, vis = 1200, total = 1250;
  const a = smoothRange(1234.5678, show, vis, total);
  const b = smoothRange(1234.5678 + 0.0731, show, vis, total);
  near(a.pxS, show / vis);
  near(a.edge - a.min, show);
  near(a.max - a.min, a.pxS * total);
  assert.ok(a.edge <= 1234.5678 && 1234.5678 - a.edge < a.pxS);
  // a moment's pixel (from the left of the plot) differs by a whole number between the two redraws
  const t = 1230.123456;
  const pa = (t - a.min) / a.pxS, pb = (t - b.min) / b.pxS;
  near(pa - pb, Math.round(pa - pb), 1e-6);
  near(pa - pb, (b.edge - a.edge) / a.pxS, 1e-6);
});

test('the slide in whole pixels, never backwards', () => {
  const r = smoothRange(100, 10, 1000, 1040); // 10 ms per pixel
  assert.equal(slidePx(r.edge, r.edge, r.pxS), 0);
  assert.equal(slidePx(r.edge + 0.0349, r.edge, r.pxS), 3);
  assert.equal(slidePx(r.edge + 0.0351, r.edge, r.pxS), 4);
  assert.equal(slidePx(r.edge - 0.05, r.edge, r.pxS), 0);
  // the right edge trails the clock by the lag
  assert.equal(LAG_S, 0.2);
});
