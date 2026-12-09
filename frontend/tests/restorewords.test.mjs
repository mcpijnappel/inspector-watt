import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  at, blockedWhy, doneText, hoursText, importLabel, installFacts, itemSub, modeLines, notEmptyText, progressFraction, progressLine,
  resultLine, snapshotLabel, WHERE_WORD,
} from '../src/lib/restorewords.ts';

const now = new Date(2026, 11, 9, 12, 0).getTime() / 1000;
const iso = (d, h, m = 0) => new Date(2026, 11, d, h, m).toISOString();
const count = (n = 0, bytes = 0, rows_bytes = 0) => ({ n, bytes, rows_bytes });
const install = (k = {}) => ({
  folder: 'pi', id: 'x', name: 'pi', version: '1.4.0', last_run: iso(9, 3), mine: false, snapshots: 2,
  newest: { name: '20261209T030000Z', at: iso(9, 3), before_update: false, why: null, app: '1.4.0', schema: '0042', rows: 10 },
  archive_only: false, recordings: count(41, 38e9), archive: count(120, 96e9, 1.6e9), bin: count(), unreadable: 0, ...k,
});
const item = (k = {}) => ({
  where: 'recordings', name: '7', id: 7, title: 'Night soak', kind: null, started_at: iso(8, 20), hours: 12, bytes: 512e6, raw_bytes: 500e6,
  rows_bytes: 12e6, board: { project: 'Weather node', revision: 'Rev B', scratch: false }, deleted_at: null, here: false, ...k,
});
const job = (k = {}) => ({
  id: 'j', kind: 'restore', mode: 'everything', folder: 'pi', snapshot: null, replace: false, started: 1, finished: null, result: null,
  error: null, stop: false, step: 'recordings', settings: null, taken_over: false, cleared: false, n: 41, done: 16, failed: [], skipped: [],
  total_bytes: 38e9, done_bytes: 15e9, archived: 0, progress: {}, ...k,
});

test('the three kinds of recordings', () => {
  assert.deepEqual(WHERE_WORD, { recordings: 'Backed up', archive: 'Archived', bin: 'Deleted' });
  assert.equal(at(null), 'never');
  assert.equal(at(iso(9, 3), now), '03:00 today');
});

test('an install folder in the list', () => {
  assert.deepEqual(installFacts(install(), now), ['v1.4.0 · last run 03:00 today', 'settings 03:00 today', '41 backed up · 38.0 GB', '120 archived · 96.0 GB']);
  assert.deepEqual(installFacts(install({ version: null, newest: null, archive_only: true, recordings: count(), archive: count(57, 96e9), bin: count(1, 2e8), unreadable: 2 }), now),
    ['last run 03:00 today', 'no settings (archive only)', '57 archived · 96.0 GB', '1 deleted · 200 MB', "2 can't be read"]);
  assert.deepEqual(installFacts(install({ recordings: count(), archive: count(), last_run: null }), now).slice(-1), ['no recordings']);
});

test('a snapshot in the picker', () => {
  const s = install().newest;
  assert.equal(snapshotLabel(s, true, now), '03:00 today · newest · v1.4.0');
  assert.equal(snapshotLabel({ ...s, at: iso(2, 21, 14), before_update: true, app: '1.3.2' }, false, now), '2 Dec 21:14 · before an update (v1.3.2)');
  assert.equal(snapshotLabel({ ...s, app: null }, false, now), '03:00 today');
  assert.equal(snapshotLabel({ ...s, app: 'dev' }, false, now), '03:00 today · dev');
  assert.equal(installFacts(install({ version: 'dev' }), now)[0], 'dev · last run 03:00 today');
});

test('an install that is not empty', () => {
  const h = { empty: false, projects: 2, recordings: 14, library: 0, removing: 0, raw_bytes: 0, free: 0, recording: false };
  assert.equal(notEmptyText(h), "This install isn't empty: it has 2 projects and 14 recordings.");
  assert.equal(notEmptyText({ ...h, projects: 0, recordings: 1, library: 1 }), "This install isn't empty: it has 1 recording and 1 library entry of its own.");
  assert.equal(notEmptyText({ ...h, library: 3 }), "This install isn't empty: it has 2 projects, 14 recordings and 3 library entries of its own.");
  assert.equal(notEmptyText({ ...h, empty: true }), null);
  assert.equal(notEmptyText(undefined), null);
});

test('what each way of restoring brings', () => {
  const d = { ...install(), snapshots_list: [], unreadable_list: [], here: {},
    items: [item(), item({ name: '8', here: true }), item({ where: 'archive', name: '3', rows_bytes: 3e6 }), item({ where: 'bin', name: '9-x' })] };
  assert.deepEqual(modeLines(d, 'everything').map((l) => l.text), ['Settings', '2 recordings whole', '1 archived, as archived']);
  assert.equal(modeLines(d, 'everything')[1].sub, '1.0 GB to copy here');
  assert.match(modeLines(d, 'everything')[2].sub, /^Rows and summaries only \(3 MB\)/);
  assert.equal(modeLines(d, 'missing')[0].text, "2 recordings that aren't here");
  assert.equal(modeLines(d, 'missing')[0].sub, '1.0 GB on the share. Nothing here changes.');
  assert.equal(modeLines({ ...d, items: [item({ here: true })] }, 'missing')[0].text, 'Every recording there is here already');
  assert.match(modeLines(d, 'settings')[0].sub, /stay, linked again to their project by name/);
  assert.equal(modeLines({ ...d, newest: null, archive_only: true }, 'everything')[0].text, 'No settings on the share (archive only)');
});

test('a recording in the import picker', () => {
  assert.deepEqual(itemSub(item(), now), ['Weather node · Rev B', '20:00 yesterday · 12 h']);
  assert.deepEqual(itemSub(item({ board: { scratch: true }, hours: 0.5, deleted_at: iso(9, 9), here: true }), now),
    ['Scratch', '20:00 yesterday · 30 min', 'deleted 09:00 today', 'here already']);
  assert.deepEqual(itemSub(item({ board: null, started_at: null }), now).slice(0, 2), ['no board', 'never · 12 h']);
  assert.equal(hoursText(0.001), '4 s');
  assert.equal(hoursText(2.04), '2.0 h');
  assert.equal(hoursText(24), '24 h');
  assert.equal(importLabel([]), 'Import');
  assert.equal(importLabel([item(), item({ bytes: 220e6 })]), 'Import 2 (732 MB)');
});

test('while it runs', () => {
  assert.equal(progressLine(job({ progress: { name: 'Soak 24 h', done: 2e8 } })), 'Recordings 17 of 41 · 15.2 GB of 38.0 GB · “Soak 24 h”');
  assert.equal(progressLine(job({ kind: 'import', n: 2, done: 0, total_bytes: 7e8, done_bytes: 0 })), 'Importing 1 of 2 · 0 MB of 700 MB');
  assert.equal(progressLine(job({ step: 'settings' })), 'Settings…');
  assert.equal(progressLine(job({ step: 'clearing' })), "Deleting what's on this install…");
  assert.equal(progressLine(job({ progress: { waiting: true } })), 'Waiting for the recording to end…');
  assert.equal(progressFraction(job({ progress: { done: 1e9 } })), 16e9 / 38e9);
  assert.equal(progressFraction(job({ total_bytes: 0, n: 4, done: 1 })), 0.25);
  assert.equal(progressFraction(job({ total_bytes: 0, n: 0, done: 0 })), 0);
  assert.deepEqual(resultLine(job()), { text: 'Restoring from pi', state: 'busy' });
  assert.deepEqual(resultLine(job({ kind: 'import' })), { text: 'Importing from pi', state: 'busy' });
});

test('how it ended', () => {
  const ok = job({ result: 'ok', done: 41, n: 41, archived: 0, settings: { tables: {}, to_scratch: 0, app: null }, taken_over: true });
  assert.deepEqual(resultLine(ok), { text: 'Restored from pi', state: 'ok' });
  assert.equal(doneText(ok), "The settings and 41 recordings are back. This install backs up into pi's folder from now on.");
  assert.equal(doneText({ ...ok, n: 161, done: 161, archived: 120 }), "The settings, 41 recordings and 120 archived are back. This install backs up into pi's folder from now on.");
  assert.equal(doneText(job({ result: 'ok', mode: 'missing', n: 1, done: 1 })), '1 recording is back.');
  assert.equal(doneText(job({ result: 'ok', mode: 'missing', n: 0, done: 0 })), 'Nothing needed restoring.');
  assert.equal(doneText(job({ result: 'ok', mode: 'settings', n: 0, done: 0, settings: { tables: {}, to_scratch: 2, app: null } })),
    'The settings are back. 2 recordings went to Scratch: those settings have no project of that name.');
  const part = job({ kind: 'import', mode: 'import', result: 'partial', n: 2, done: 1, failed: [{ name: '8', where: 'recordings', title: 'Night soak', message: 'gone from the share' }] });
  assert.deepEqual(resultLine(part), { text: 'Imported from pi', state: 'warn' });
  assert.equal(doneText(part), "1 recording imported. 1 recording couldn't be imported: Night soak (gone from the share).");
  assert.deepEqual(resultLine(job({ result: 'stopped' })), { text: 'Stopped at 16 of 41', state: 'warn' });
  assert.equal(doneText(job({ result: 'stopped' })), "What's in stays. Go on brings the rest.");
  assert.deepEqual(resultLine(job({ result: 'failed' })), { text: 'Restore from pi failed', state: 'bad' });
  assert.equal(doneText(job({ result: 'failed', error: 'The share is gone.' })), "The share is gone. What's in stays; Go on tries the rest again.");
});

test('when Restore and Import wait', () => {
  assert.equal(blockedWhy(false, false), null);
  assert.equal(blockedWhy(true, false), 'A recording is running: restore and import wait until it has stopped.');
  assert.equal(blockedWhy(true, true), 'A restore or import is running.');
});
