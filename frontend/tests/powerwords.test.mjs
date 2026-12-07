import assert from 'node:assert/strict';
import { test } from 'node:test';

import { afterWords, dialogWords, machineName, menuLabel, waited } from '../src/lib/powerwords.ts';

const base = { action: 'poweroff', name: 'the Pi', ready: true, recording: null, flashing: null, boardOn: true };

test('the machine is the Pi, or this computer', () => {
  assert.equal(machineName('pi'), 'the Pi');
  assert.equal(machineName('x86'), 'this computer');
  assert.equal(machineName(undefined), 'this computer');
  assert.equal(menuLabel('reboot', 'the Pi'), 'Restart the Pi…');
  assert.equal(menuLabel('poweroff', 'this computer'), 'Shut down this computer…');
});

test('shut down and restart ask first, and say the board goes off', () => {
  const w = dialogWords(base);
  assert.equal(w.title, 'Shut down the Pi?');
  assert.equal(w.button, 'Shut down');
  assert.match(w.body, /unplug the power and plug it back in/);
  assert.equal(w.note, "The board's power from the PPK2 goes off first.");
  const r = dialogWords({ ...base, action: 'reboot', boardOn: false, name: 'this computer' });
  assert.equal(r.title, 'Restart this computer?');
  assert.equal(r.button, 'Restart');
  assert.match(r.body, /Back in about a minute/);
  assert.equal(r.note, null);
});

test('a running recording is named and stopped first', () => {
  const w = dialogWords({ ...base, boardOn: false, recording: { id: 103, name: 'overnight soak', duration_s: 8040 } });
  assert.equal(w.title, 'A recording is running');
  assert.equal(w.body, '"#103 overnight soak" has been recording for 2 h 14 min. Shutting down stops it first and saves it as it is.');
  assert.equal(w.button, 'Stop recording and shut down');
  assert.ok(w.note);
  assert.equal(dialogWords({ ...base, action: 'reboot', recording: { id: 1, name: 'x', duration_s: null } }).button, 'Stop recording and restart');
});

test('nothing to confirm while flashing or without the helper', () => {
  const f = dialogWords({ ...base, flashing: 'flashing', recording: { id: 1, name: 'x', duration_s: 1 } });
  assert.equal(f.button, null);
  assert.match(f.body, /Firmware is being flashed/);
  const n = dialogWords({ ...base, ready: false, flashing: 'flashing' });
  assert.equal(n.button, null);
  assert.match(n.body, /set up once/);
});

test('afterwards', () => {
  const pi = afterWords('poweroff', 'the Pi', true, false);
  assert.equal(pi.title, 'Shutting down…');
  assert.match(pi.body, /green light stops flickering, in about 10 seconds/);
  assert.equal(pi.foot, 'The Pi is still shutting down…');
  assert.equal(afterWords('poweroff', 'the Pi', true, true).foot, "This page can't reach the Pi any more.");
  assert.doesNotMatch(afterWords('poweroff', 'this computer', false, true).body, /green light/);
  const r = afterWords('reboot', 'the Pi', true, false);
  assert.equal(r.title, 'Restarting…');
  assert.match(r.body, /reconnects by itself/);
  assert.equal(waited(34.6), '34 s');
  assert.equal(waited(125), '2 min 5 s');
});
