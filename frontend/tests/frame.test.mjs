// The frame: when the second column shows, and the words and search of its session list (lib/frame.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { columnFor, found, shownFor, stateOf, step } from '../src/lib/frame.ts';

const at = (o) => ({ wide: true, phone: false, folded: false, ...o });

test('the session list stands next to a session, the bench controls next to Live, the rest has no column', () => {
  assert.equal(columnFor({ name: 'session' }, false), 'sessions');
  assert.equal(columnFor({ name: 'project', tab: 'live' }, true), 'bench');
  assert.equal(columnFor({ name: 'project', tab: 'live' }, false), null); // its board isn't on the bench
  for (const tab of ['overview', 'sessions', 'hardware', 'phases']) assert.equal(columnFor({ name: 'project', tab }, true), null);
  for (const name of ['compare', 'setup', 'projects', 'library', 'settings', 'landing']) assert.equal(columnFor({ name }, true), null);
});

test('wide: open, or folded by hand; narrower: always a button; a phone: neither', () => {
  assert.deepEqual(shownFor('sessions', at({})), { column: true, button: false });
  assert.deepEqual(shownFor('sessions', at({ folded: true })), { column: false, button: true });
  assert.deepEqual(shownFor('sessions', at({ wide: false })), { column: false, button: true });
  assert.deepEqual(shownFor('sessions', at({ wide: false, phone: true })), { column: false, button: false });
  assert.deepEqual(shownFor('bench', at({})), { column: true, button: false });
  assert.deepEqual(shownFor('bench', at({ folded: true })), { column: false, button: true });
  assert.deepEqual(shownFor('bench', at({ wide: false })), { column: false, button: false }); // the strip above the chart has them
  assert.deepEqual(shownFor(null, at({})), { column: false, button: false });
});

test('a session says its state, one at a time', () => {
  const s = (status, config = {}) => ({ id: 7, status, config });
  assert.equal(stateOf(s('stopped')), null);
  assert.equal(stateOf(s('running'), 7).word, 'recording');
  assert.equal(stateOf(s('running')).word, 'running');
  assert.equal(stateOf(s('interrupted')).tone, 'warn');
  assert.equal(stateOf(s('stopped', { archived: { at: '2026-01-01T00:00:00Z', bytes: 1 } })).word, 'archived');
});

test('search: names, notes and numbers, in this project only', () => {
  const all = [
    { id: 5, name: 'Upload every 5 min', notes: '', project_id: 1 },
    { id: 53, name: 'Sleep only', notes: 'probe off', project_id: 1 },
    { id: 54, name: 'Sleep only', notes: '', project_id: 2 },
  ];
  const ids = (q) => found(all, 1, q).map((s) => s.id);
  assert.deepEqual(ids(''), [5, 53]);
  assert.deepEqual(ids(' SLEEP '), [53]);
  assert.deepEqual(ids('probe'), [53]);
  assert.deepEqual(ids('#53'), [53]);
  assert.deepEqual(ids('5'), [5]);
  assert.deepEqual(found(all, null), []);
});

test('the arrow keys walk a list and stop at its ends', () => {
  assert.equal(step('ArrowDown', -1, 3), 0);
  assert.equal(step('ArrowDown', 2, 3), 2);
  assert.equal(step('ArrowUp', 0, 3), 0);
  assert.equal(step('ArrowUp', -1, 3), 2);
  assert.equal(step('End', 0, 3), 2);
  assert.equal(step('Home', 2, 3), 0);
  assert.equal(step('Enter', 0, 3), null);
  assert.equal(step('ArrowDown', -1, 0), null);
});
