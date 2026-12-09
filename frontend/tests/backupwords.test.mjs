import assert from 'node:assert/strict';
import { test } from 'node:test';

import { binNote, healthLine, nextWords, pendingWords, progress, runErrors, runResult, runWhat, size, statusLine, took, triggerWord, when } from '../src/lib/backupwords.ts';

const run = (k = {}) => ({ id: 'a', started: 1000, finished: 1041, trigger: 'schedule', result: 'ok', bytes: 212e6, written: 2, small: 0,
  binned: 0, expired: 0, snapshot: '20261209T030000Z', waited_s: 0, errors: [], error: null, ...k });
const report = (k = {}) => ({ settings: {}, phase: 'idle', trigger: null, progress: {}, recording: false, next: null, last_good: null,
  pending: { recordings: 0, bytes: 0 }, share: null, runs: [], warnings: [], ...k });

test('what a run did', () => {
  assert.equal(runWhat(run()), 'Schedule · 2 recordings, settings');
  assert.equal(runWhat(run({ written: 0, snapshot: null })), 'Schedule · nothing new');
  assert.equal(runWhat(run({ trigger: 'after_recording', written: 1, snapshot: null, small: 1, binned: 2, waited_s: 4320 })),
    'After a recording · 1 recording, 1 recording updated, 2 to the bin · waited 1 h 12 min for a recording');
  assert.equal(runWhat(run({ trigger: 'before_update', written: 0 })), 'Before an update · settings');
  assert.equal(runWhat(run({ result: 'failed', written: 0, snapshot: null })), 'Schedule');
  assert.equal(triggerWord('before_reboot'), 'Before a restart');
  assert.equal(triggerWord('something new'), 'Backup');
});

test('its result is never colour alone', () => {
  assert.deepEqual(runResult(run()), { state: 'ok', text: 'OK' });
  assert.deepEqual(runResult(run({ result: 'partial', errors: [{ id: 41, message: 'x' }] })), { state: 'warn', text: '1 error' });
  assert.deepEqual(runResult(run({ result: 'failed' })), { state: 'bad', text: 'Failed' });
  assert.equal(took(run()), '41 s');
  assert.equal(took(run({ finished: null })), '–');
  assert.deepEqual(runErrors(run({ error: { code: 'unreachable', message: 'Can\'t reach nas.' }, errors: [{ id: 41, message: 'unreadable' }] })),
    ["Can't reach nas.", '#41: unreadable']);
});

test('sizes and times', () => {
  assert.equal(size(812e3), '812 kB');
  assert.equal(size(300), '1 kB');
  assert.equal(size(212e6), '212 MB');
  const now = new Date(2026, 11, 9, 12, 0).getTime() / 1000;
  assert.equal(when(new Date(2026, 11, 9, 3, 0).getTime() / 1000, now), '03:00 today');
  assert.equal(when(new Date(2026, 11, 8, 3, 0).getTime() / 1000, now), '03:00 yesterday');
  assert.equal(when(new Date(2026, 11, 10, 3, 0).getTime() / 1000, now), '03:00 tomorrow');
  assert.equal(when(new Date(2026, 11, 1, 21, 5).getTime() / 1000, now), '1 Dec 21:05');
});

test('what it is doing now', () => {
  assert.equal(statusLine(report()), null);
  assert.match(statusLine(report({ phase: 'waiting' })), /^Waiting for the recording to end/);
  const r = report({ phase: 'running', progress: { step: 'recordings', n: 2, of: 3, done: 340e6, total: 700e6 } });
  assert.equal(statusLine(r), 'Backing up recording 2 of 3 · 340 MB of 700 MB');
  assert.ok(Math.abs(progress(r) - 340 / 700) < 1e-9);
  assert.equal(progress(report({ phase: 'running', progress: { step: 'snapshot' } })), null);
  assert.equal(statusLine(report({ phase: 'running', progress: { step: 'small', id: 7 } })), 'Updating recording #7');
});

test('when the next one is, and what waits', () => {
  const now = new Date(2026, 11, 9, 12, 0).getTime() / 1000;
  const at = new Date(2026, 11, 10, 3, 0).getTime() / 1000;
  assert.equal(nextWords(report(), now), null);
  assert.equal(nextWords(report({ next: { at, why: 'schedule' } }), now), 'Next: 03:00 tomorrow');
  assert.equal(nextWords(report({ next: { at, why: 'retry' } }), now), 'Tries again at 03:00 tomorrow');
  assert.equal(nextWords(report({ next: { at, why: 'after_recording' }, recording: true }), now), 'Next: once the recording ends');
  assert.equal(pendingWords(report()), null);
  assert.equal(pendingWords(report({ pending: { recordings: 1, bytes: 680e6 } })), 'Not on the share yet: 1 recording (680 MB)');
});

test('deleting says where the copy goes', () => {
  const b = { enabled: true, phase: 'idle', last_good: null, failed: null, bin_days: 30 };
  assert.equal(binNote(b, false), 'Its copy on the backup share goes to the bin for 30 days.');
  assert.equal(binNote({ ...b, bin_days: 1 }, false), 'Its copy on the backup share goes to the bin for 1 day.');
  assert.equal(binNote({ ...b, bin_days: 0 }, false), 'Its copy on the backup share is deleted too.');
  assert.equal(binNote(b, true), null);
  assert.equal(binNote({ ...b, enabled: false }, false), null);
  assert.equal(binNote(undefined, false), null);
  assert.equal(binNote({ ...b, enabled: false }, false, true), 'Its archived copy on the share goes to the bin for 30 days.');
  assert.equal(binNote(b, true, true), 'Its archived copy on the share goes to the bin for 30 days.');
});

test('the Health line', () => {
  const now = new Date(2026, 11, 9, 12, 0).getTime() / 1000;
  const b = { enabled: true, phase: 'idle', last_good: new Date(2026, 11, 9, 3, 0).getTime() / 1000, failed: null, bin_days: 30 };
  assert.deepEqual(healthLine(undefined), { text: 'off', state: 'off' });
  assert.deepEqual(healthLine(b, now), { text: 'last good 03:00 today', state: 'ok' });
  assert.deepEqual(healthLine({ ...b, failed: { code: 'login', message: 'refused' } }, now), { text: 'last run failed: refused', state: 'warn' });
  assert.equal(healthLine({ ...b, last_good: null }, now).text, 'no backup yet');
  assert.equal(healthLine({ ...b, phase: 'waiting' }, now).text, 'waiting for the recording to end');
});
