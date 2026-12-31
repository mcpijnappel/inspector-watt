// The lost count and since when it counts (lib/lost.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { lostBetween, sinceText } from '../src/lib/lost.ts';

const at = (...a) => new Date(...a).getTime() / 1000;

test('since when it counts: only after a reset', () => {
  const now = new Date(2026, 11, 30, 23, 5);
  assert.equal(sinceText({ lost: 0, lost_since: at(2026, 11, 30, 22, 40, 59) }, now), 'since 22:40');
  assert.equal(sinceText({ lost: 3, lost_since: at(2026, 11, 30, 0, 0) }, now), 'since 00:00');
  for (const s of [null, undefined, { lost: 3 }, { lost: 3, lost_since: null }]) assert.equal(sinceText(s, now), '');
});

test('on another day it says which', () => {
  assert.equal(sinceText({ lost: 0, lost_since: at(2026, 11, 30, 22, 40) }, new Date(2026, 11, 31, 0, 1)), 'since 30 Dec 22:40');
  assert.equal(sinceText({ lost: 0, lost_since: at(2025, 11, 30, 22, 40) }, new Date(2026, 11, 30, 23, 0)), 'since 30 Dec 22:40');
});

test('lost between two looks, also with a reset in between', () => {
  assert.equal(lostBetween({ lost: 500, lost_since: null }, { lost: 512, lost_since: null }), 12);
  assert.equal(lostBetween({ lost: 500 }, { lost: 500, lost_since: null }), 0);
  assert.equal(lostBetween({ lost: 500, lost_since: null }, { lost: 0, lost_since: 10 }), 0);
  assert.equal(lostBetween({ lost: 500, lost_since: 5 }, { lost: 7, lost_since: 10 }), 7);
});
