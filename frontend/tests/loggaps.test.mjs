import assert from 'node:assert/strict';
import { test } from 'node:test';

import { gapSpans, gapText, withGaps } from '../src/lib/loggaps.ts';

const line = (x) => ({ x });
const gap = (x, end, reason = 'the analyzer stopped streaming') => ({ x, gap: { end, reason } });

test('a lost stretch goes among the lines where it begins', () => {
  const got = withGaps([line(1), line(2), line(9)], [gap(0.5, 0.9), gap(2, 8), gap(10, 11)]);
  assert.deepEqual(got.map((l) => [l.x, !!l.gap]), [[0.5, true], [1, false], [2, true], [2, false], [9, false], [10, true]]);
  assert.deepEqual(withGaps([], [gap(1, 2)]).length, 1);
  assert.deepEqual(withGaps([line(1), line(null), line(3)], []).length, 3);
  assert.deepEqual(gapSpans(got), [{ a: 0.5, b: 0.9 }, { a: 2, b: 8 }, { a: 10, b: 11 }]);
});

test('it says how long and why', () => {
  assert.deepEqual(gapText(gap(2, 8.41)), { what: '6.41 s of the log are missing.', why: 'The analyzer stopped streaming.' });
  assert.equal(gapText(gap(0, 300)).what, '5.0 min of the log are missing.');
  assert.equal(gapText(gap(0, 1, '')).why, '');
});
