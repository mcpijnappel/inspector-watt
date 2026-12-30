// Two recordings on one time axis (lib/joined.ts, Compare): missing data stays a hole.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { outline } from '../src/lib/glow.ts';
import { joined, nearest } from '../src/lib/joined.ts';

// A misses 2..6 (one null, as the api sends it); B has a point every 0.5, just beside A's
const A = { x: [0, 1, 2, 6, 7], y: [10, 11, null, 12, 13] };
const B = { x: Array.from({ length: 15 }, (_, i) => i * 0.5 + 0.1), y: Array.from({ length: 15 }, (_, i) => 100 + i) };
const at = (x, ys, from, to) => ys.filter((_, i) => x[i] > from && x[i] < to);

test('a hole in A stays empty up to its next value', () => {
  const [x, a] = joined(A, B);
  assert.ok(at(x, a, 1, 6).length > 8);
  assert.ok(at(x, a, 1, 6).every((v) => v === null));
  assert.equal(a[x.indexOf(6)], 12);
});

test('outside the hole the lines run on past the points of the other one', () => {
  const [x, a, b] = joined(A, B);
  assert.ok(at(x, a, 0, 1).every((v) => v === undefined));
  assert.ok(at(x, a, 6, 7).every((v) => v === undefined));
  assert.ok(!b.includes(null)); // B misses nothing
  assert.deepEqual(b.filter((v) => v !== undefined), B.y);
});

test('a hole in B, and both on the same times', () => {
  const [x, b, a] = joined(B, A);
  assert.ok(at(x, a, 1, 6).every((v) => v === null));
  assert.ok(!b.includes(null));
  assert.deepEqual(joined(A, A)[1], A.y);
});

test('the glow breaks at the hole as well', () => {
  const [x, a] = joined(A, B);
  const runs = outline(0, x.length - 1, (i) => (a[i] == null ? a[i] : [x[i] * 100, a[i] * 10]), 3, 2);
  assert.equal(runs.length, 2);
  assert.equal(runs[0].at(-1)[0], 100);
  assert.equal(runs[1][0][0], 600);
});

test('under the mouse: the closest value, but nothing in a hole or from across it', () => {
  const [x, a, b] = joined(A, B);
  const i = (t) => x.findIndex((v) => Math.abs(v - t) < 1e-9);
  assert.equal(nearest(a, i(1)), 11);
  assert.equal(nearest(a, i(0.1)), 10);
  assert.equal(nearest(a, i(4.1)), null);
  assert.equal(nearest(b, i(6)), 111); // as many points away as 112: the left one
  assert.equal(nearest([5, null, undefined], 2), null);
  assert.equal(nearest([undefined, undefined, 7], 0, 2), null); // out of reach
});
