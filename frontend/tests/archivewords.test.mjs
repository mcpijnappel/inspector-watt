import assert from 'node:assert/strict';
import { test } from 'node:test';

import { archiveLabel, archivedOf, busyText, gb, inPlace, isKept, logLine, oldestLabel, whyNot } from '../src/lib/archivewords.ts';

const rec = (k = {}) => ({ id: 7, status: 'stopped', config: {}, project_id: 2, raw_bytes: 1.4e9, ...k });

test('the marks in a session config', () => {
  assert.equal(archivedOf({}), null);
  assert.deepEqual(archivedOf({ archived: { at: 'x', bytes: 5, only_1s: false } }), { at: 'x', bytes: 5, only_1s: false });
  assert.equal(isKept({ keep: true }), true);
  assert.equal(isKept({ keep: 'yes' }), false);
  assert.equal(inPlace({}, 'here'), true);
  assert.equal(inPlace({ archived: {} }, 'here'), false);
  assert.equal(inPlace({ archived: {} }, 'archived'), true);
  assert.equal(inPlace({}, 'all'), true);
});

test('never the running one, Scratch or a pinned one', () => {
  assert.equal(whyNot(rec(), 1), null);
  assert.equal(whyNot(rec({ status: 'running' }), 1), "It's recording.");
  assert.match(whyNot(rec({ project_id: 1 }), 1), /^Scratch/);
  assert.match(whyNot(rec({ config: { keep: true } }), 1), /Keep on this computer/);
  assert.match(whyNot(rec({ config: { archived: {} } }), 1), /already/);
  assert.match(whyNot(rec({ raw_bytes: 0 }), 1), /no full-rate files/);
});

test('the buttons say how much they free', () => {
  assert.equal(gb(1.43e9), '1.4 GB');
  assert.equal(gb(23e9), '23 GB');
  assert.equal(gb(350e6), '350 MB');
  assert.equal(archiveLabel(3, 2.1e9), 'Archive 3 (frees 2.1 GB)');
  assert.equal(archiveLabel(1, 0), 'Archive 1');
  assert.equal(oldestLabel(3, 4.2e9), 'Archive the oldest 3 recordings (frees about 4.2 GB)');
  assert.equal(oldestLabel(1, 7e8), 'Archive the oldest recording (frees about 700 MB)');
});

test('what it is doing now', () => {
  assert.equal(busyText({ op: 'archive', id: 7, name: 'Soak 24 h', step: 'writing', done: 340e6, total: 702e6 }),
    'Archiving “Soak 24 h”: writing it to the share, 340 MB of 702 MB');
  assert.equal(busyText({ op: 'fetch', id: 7, name: 'Soak', step: 'waiting', done: 0, total: 1e9 }),
    'Fetching back “Soak”: waiting for the recording to end');
  assert.equal(busyText({ op: 'step_down', id: 7, name: 'Soak', step: 'summary', done: 3, total: 26 }),
    'Dropping the 10 ms summary of “Soak”: hour 4 of 26');
});

test('the recent steps, never colour alone', () => {
  const e = (k = {}) => ({ at: 0, op: 'archive', id: 7, name: 'Soak', result: 'ok', message: '', trigger: 'manual', bytes: 1.4e9, ...k });
  assert.deepEqual(logLine(e()), { text: 'Archived “Soak”, 1.4 GB', state: 'ok', result: 'Done' });
  assert.deepEqual(logLine(e({ trigger: 'auto' })).text, 'Archived “Soak”, 1.4 GB (disk low)');
  assert.deepEqual(logLine(e({ result: 'skipped', message: "It's recording.", name: null })),
    { text: "Archive #7: It's recording.", state: 'warn', result: 'Not now' });
  assert.deepEqual(logLine(e({ op: 'fetch', result: 'failed', message: 'Not enough room here.' })),
    { text: 'Fetch back “Soak”: Not enough room here.', state: 'bad', result: 'Failed' });
});
