// The current line's colour and glow (lib/glow.ts).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { drawGlow, fade, GLOW, HIGH_A, LOW_A, outline, rampColor, rampStops } from '../src/lib/glow.ts';

const RAMP = ['#d98200', '#ffb020', '#fff3d2'];
const css = readFileSync(new URL('../src/app.css', import.meta.url), 'utf8');
const lum = (c) => {
  const v = (c.startsWith('#') ? [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)) : c.match(/\d+/g).map(Number)).map((x) => ((x /= 255) <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2];
};
const contrast = (a, b) => (Math.max(lum(a), lum(b)) + 0.05) / (Math.min(lum(a), lum(b)) + 0.05);

test('the ends of the ramp hold below and above it, also for 0, negative and missing current', () => {
  for (const a of [LOW_A, 1e-9, 0, -1e-6, NaN]) assert.equal(rampColor(a, RAMP), 'rgb(217, 130, 0)');
  for (const a of [HIGH_A, 1, 10]) assert.equal(rampColor(a, RAMP), 'rgb(255, 243, 210)');
});

test('more current is lighter all the way up', () => {
  let last = -1;
  for (let a = LOW_A; a <= HIGH_A; a *= 1.5) {
    const l = lum(rampColor(a, RAMP));
    assert.ok(l > last, `${a} A`);
    last = l;
  }
});

test('stops run from the top to the bottom of the chart', () => {
  const s = rampStops((f) => HIGH_A * (1 - f), RAMP, 4);
  assert.deepEqual(s.map(([f]) => f), [0, 0.25, 0.5, 0.75, 1]);
  assert.equal(s[0][1], 'rgb(255, 243, 210)');
  assert.equal(s[4][1], 'rgb(217, 130, 0)');
});

test('in both themes the whole line keeps 3 : 1 on the panel', () => {
  const [dark, light] = css.split(":root[data-theme='light']");
  for (const part of [dark, light]) {
    const t = (n) => part.match(new RegExp(`--${n}: (#[0-9a-f]{6});`))[1];
    const ramp = [t('current-low'), t('current'), t('current-high')];
    for (let a = 1e-6; a < 1; a *= 2) assert.ok(contrast(rampColor(a, ramp), t('panel')) >= 3, `${a} A on ${t('panel')}`);
  }
});

test('fade gives a colour a canvas takes', () => assert.equal(fade('#ffb020', 0.2), 'rgba(255, 176, 32, 0.2)'));

test('the outline: a noisy level line becomes one straight piece', () => {
  const ys = Array.from({ length: 300 }, (_, i) => 50 + ((i * 7) % 5) * 0.4);
  const [run, ...more] = outline(0, 299, (i) => [i, ys[i]], 3, 2);
  assert.equal(more.length, 0);
  assert.deepEqual(run.map(([x]) => x), [0, 299]);
  for (const [, y] of run) assert.ok(Math.abs(y - 51) <= 2);
});

test('the outline keeps a peak of one point and both sides of a step, at their own place', () => {
  const [peak] = outline(0, 100, (i) => [i, i === 40 ? 10 : 80], 3, 2);
  assert.ok(peak.some(([x, y]) => x === 40 && y === 10));
  assert.deepEqual([peak[0], peak.at(-1)], [[0, 80], [100, 80]]);
  const [step] = outline(0, 100, (i) => [i, i < 50 ? 80 : 20], 3, 2);
  const up = step.findIndex(([, y]) => y === 20);
  assert.equal(step[up - 1][1], 80);
  assert.ok(step[up][0] - step[up - 1][0] <= 3 && step[up][0] >= 50 && step[up - 1][0] < 50);
});

test('the outline stops at a gap, and skips points this line does not have', () => {
  const runs = outline(0, 9, (i) => (i === 4 ? null : i === 7 ? undefined : [i * 10, 5]), 3, 2);
  assert.deepEqual(runs.map((r) => [r[0][0], r.at(-1)[0]]), [[0, 30], [50, 90]]);
  assert.deepEqual(outline(0, 3, () => null, 3, 2), []);
  assert.deepEqual(outline(0, -1, () => [0, 0], 3, 2), []);
});

test('scrolled by one pixel, the outline takes the same points again', () => {
  const y = (i) => 50 + 20 * Math.sin(i / 5);
  const cut = (shift) => outline(0, 200, (i) => [i - shift, y(i)], 3, 2, -shift)[0].map(([x, v]) => [x + shift, v]);
  assert.deepEqual(cut(0), cut(1));
  assert.deepEqual(cut(0), cut(2));
});

test('the glow goes behind what is drawn, inside the plot, and leaves the canvas as it was', () => {
  const calls = [];
  const state = { globalAlpha: 1 };
  const strokes = [];
  const ctx = new Proxy(state, {
    get: (o, k) => (k in o ? o[k] : (...a) => (calls.push([k, ...a]), k === 'stroke' && strokes.push([o.lineWidth, o.globalAlpha, o.globalCompositeOperation]))),
    set: (o, k, v) => ((o[k] = v), true),
  });
  const box = { left: 10, top: 5, width: 100, height: 50 };
  drawGlow(ctx, box, 2, [], '#ffb020');
  assert.equal(calls.length, 0);
  drawGlow(ctx, box, 2, [[[10, 20], [60, 30]]], '#ffb020', 'fill');
  assert.deepEqual(strokes, GLOW.map(([w, a]) => [w * 2, a, 'destination-over']));
  const names = calls.map(([k]) => k);
  assert.deepEqual([names[0], names.at(-1)], ['save', 'restore']);
  assert.ok(names.indexOf('clip') < names.indexOf('fill') && names.indexOf('fill') < names.indexOf('stroke'));
  assert.deepEqual(calls.filter(([k]) => k === 'lineTo'), [['lineTo', 60, 30], ['lineTo', 60, 55], ['lineTo', 10, 55], ['lineTo', 60, 30]]);
});
