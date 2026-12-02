import assert from 'node:assert/strict';
import { test } from 'node:test';

import { byKind, byPlace, checksFor, fromLabels, kindColor, kindText, levelRows, markFine, pointsOf, pointToSave, signalChoice, sinceText, toSave, unchecked, usesOn, warned } from '../src/lib/pinmap.ts';

// a light-sensor node's hardware 0.1 (Rev A), as the api gives it back
const USES = [
  { id: 'u1', pin: 'D4', name: 'SDA', kind: 'i2c_sda', for: [], notes: '', source: 'you', checked: true, status: 'same' },
  { id: 'u2', pin: 'D5', name: 'SCL', kind: 'i2c_scl', for: [], notes: '', source: 'you', checked: true, status: 'same' },
  { id: 'u3', pin: 'D6', name: 'Log TX', kind: 'uart_tx', for: [], notes: '' },
  { id: 'u5', pin: 'D8', name: 'Sensor power', kind: 'output', for: ['s1'], notes: '' },
  { id: 'u6', pin: 'D10', name: 'LED data', kind: 'output', for: [], notes: '', status: 'moved', was: 'D3',
    fine: [{ check: 'strap', reason: 'pulled up', pin: 'D10' }] },
  { id: 'u7', pin: 'D0', name: 'Battery voltage', kind: 'analog', for: [], notes: '', status: 'added' },
  { id: 'u8', pin: 'D2', name: 'Accel. interrupt', kind: 'interrupt', wake: true, for: [], notes: '', source: 'agent', checked: false },
];

test('the table sorts by kind of use, then by pin number', () => {
  assert.deepEqual(byKind(USES).map((u) => u.pin), ['D4', 'D5', 'D6', 'D8', 'D10', 'D2', 'D0']);
  assert.deepEqual(byKind([{ kind: 'output', pin: 'D10' }, { kind: 'output', pin: 'D9' }, { kind: 'output', pin: 'A1' }]).map((u) => u.pin),
    ['A1', 'D9', 'D10']);
});

test('kinds have words and a category colour, never one meaning only by colour', () => {
  assert.equal(kindColor('i2c_sda'), 'var(--cat-1)');
  assert.equal(kindColor('uart_rx'), 'var(--cat-2)');
  assert.equal(kindColor('other'), 'var(--cat-6)');
  assert.equal(kindText(USES[6]), 'interrupt, wakes');
  assert.equal(kindText({ kind: 'interrupt' }), 'interrupt');
  assert.equal(kindText(USES[5]), 'analog in');
});

test('what changed since the revision before, and who wrote it', () => {
  assert.equal(sinceText(USES[4], 'Rev A', 'Rev B'), 'moved from D3');
  assert.equal(sinceText(USES[5], 'Rev A', 'Rev B'), 'new in Rev B');
  assert.equal(sinceText(USES[0], 'Rev A', 'Rev B'), 'same as Rev A');
  assert.equal(sinceText(USES[0], null, 'Rev A'), ''); // the first revision
  assert.deepEqual(USES.filter(unchecked).map((u) => u.id), ['u8']);
  assert.deepEqual(usesOn(USES, 'D4').map((u) => u.name), ['SDA']);
});

test("a board's checks: warnings first, then notes, the ones marked fine last", () => {
  const board = { checks: [
    { code: 'strap', level: 'warn', use: 'u6', pin: 'D10', message: 'strap', fine: 'pulled up' },
    { code: 'onboard', level: 'warn', use: 'u6', pin: 'D10', message: 'boot button', fine: null },
  ] };
  const m = { checks: [{ code: 'no_i2c', level: 'note', use: null, pin: null, message: 'no SCL', fine: null }] };
  assert.deepEqual(checksFor(m, board).map((c) => c.code), ['onboard', 'no_i2c', 'strap']);
  assert.deepEqual(checksFor(m, null).map((c) => c.code), ['no_i2c']);
  assert.equal(warned(board.checks, 'D10'), true);
  assert.equal(warned([board.checks[0]], 'D10'), false); // only a warning marked fine
});

test('marking a warning fine changes only that check on that use, and saves without the view fields', () => {
  const c = { code: 'onboard', level: 'warn', use: 'u6', pin: 'D10', message: '', fine: null };
  const out = markFine(USES, c, 'the LED is off at boot');
  const led = out.find((u) => u.id === 'u6');
  assert.deepEqual(led.fine, [{ check: 'strap', reason: 'pulled up', pin: 'D10' }, { check: 'onboard', reason: 'the LED is off at boot', pin: 'D10' }]);
  assert.equal('status' in led || 'was' in led, false);
  assert.deepEqual(markFine(USES, { ...c, code: 'strap' }, null).find((u) => u.id === 'u6').fine, []);
  assert.deepEqual(toSave(USES[0]), { id: 'u1', pin: 'D4', name: 'SDA', kind: 'i2c_sda', for: [], notes: '', source: 'you', checked: true });
});

test("a first map from the board's own labels: its I2C and UART pins", () => {
  const xiao = { pins: [
    { pin: 'D0', gpio: 'GPIO0', label: 'A0', can: [] }, { pin: 'D4', gpio: 'GPIO22', label: 'SDA', default: ['i2c_sda'], can: [] },
    { pin: 'D5', gpio: 'GPIO23', label: 'SCL', default: ['i2c_scl'], can: [] }, { pin: 'D6', gpio: 'GPIO16', label: 'TX', default: ['uart_tx'], can: [] },
    { pin: 'D7', gpio: 'GPIO17', label: 'RX', default: ['uart_rx'], can: [] }, { pin: 'D8', gpio: 'GPIO19', label: 'SCK', default: ['spi_sck'], can: [] },
  ] };
  assert.deepEqual(fromLabels(xiao).map((u) => `${u.name}@${u.pin}:${u.kind}`), ['SDA@D4:i2c_sda', 'SCL@D5:i2c_scl', 'TX@D6:uart_tx', 'RX@D7:uart_rx']);
});

// a carrier PCB: SDA and SCL on J1, the log on a test point, power and ground on J1 too
const POINTS = [
  { id: 'x1', at: 'J1-10', group: 'J1', signal: 'gnd', notes: '', label: 'GND', use: null, pin: null, kind: null },
  { id: 'x2', at: 'J1-3', group: 'J1', signal: 'u1', notes: '', label: 'SDA', use: 'u1', pin: 'D4', kind: 'i2c_sda' },
  { id: 'x3', at: 'TP1', group: '', signal: 'u3', notes: 'under the battery', label: 'Log TX', use: 'u3', pin: 'D6', kind: 'uart_tx',
    source: 'agent', checked: false },
  { id: 'x4', at: 'J1-2', group: 'J1', signal: '3v3', notes: '', label: '3V3', use: null, pin: null, kind: null },
  { id: 'x5', at: 'TP3', group: '', signal: 'u1', notes: '', label: 'SDA', use: 'u1', pin: 'D4', kind: 'i2c_sda' },
];

test('outside points: one row per signal, then the ones no pin is behind', () => {
  assert.deepEqual(pointsOf(POINTS, 'u1').map((p) => p.at), ['J1-3', 'TP3']);
  assert.deepEqual(byPlace(POINTS).map((p) => p.at), ['J1-2', 'J1-3', 'J1-10', 'TP1', 'TP3']);
  const rows = levelRows(USES, POINTS);
  assert.deepEqual(rows.map((r) => [r.use?.name ?? null, r.points.map((p) => p.at)]), [
    ['SDA', ['J1-3', 'TP3']], ['SCL', []], ['Log TX', ['TP1']], ['Sensor power', []], ['LED data', []], ['Accel. interrupt', []],
    ['Battery voltage', []], [null, ['J1-2']], [null, ['J1-10']]]);
  assert.equal(unchecked(POINTS[2]), true);
});

test('the editor picks a use, 3V3, GND or a typed name; the api gets the point back without the view', () => {
  assert.equal(signalChoice({ signal: 'u1' }, USES), 'u1');
  assert.equal(signalChoice({ signal: 'gnd' }, USES), 'gnd');
  assert.equal(signalChoice({ signal: 'EN' }, USES), '');
  assert.equal(signalChoice({ signal: 'u99' }, USES), '');
  assert.deepEqual(pointToSave(POINTS[2]), { id: 'x3', at: 'TP1', group: '', signal: 'u3', notes: 'under the battery', source: 'agent', checked: false });
});
