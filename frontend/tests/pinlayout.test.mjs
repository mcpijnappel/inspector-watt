import assert from 'node:assert/strict';
import { test } from 'node:test';

import { pickable, pinRows, pinWords } from '../src/lib/pinlayout.ts';

const XIAO = {
  left: ['D0', 'D1', 'D2', 'D3', 'D4', 'D5', 'D6'], right: ['5V', 'GND', '3V3', 'D10', 'D9', 'D8', 'D7'],
  top: [], bottom: [], back: [], usb: 'top', other: ['MTDO'], from: 'footprint', source: 'Seeed',
};
const PINS = [
  { pin: 'D0', gpio: 'GPIO0', label: 'A0' }, { pin: 'D4', gpio: 'GPIO22', label: 'SDA' }, { pin: '5V', label: 'VBUS' },
  { pin: '3V3', label: '3V3_OUT' }, { pin: 'MTDO', gpio: 'GPIO7', label: 'JTAG' },
];

test('rows pair the left and right edge, top to bottom', () => {
  const d = pinRows(XIAO, PINS);
  assert.equal(d.rows.length, 7);
  assert.deepEqual(d.rows[0].left, { name: 'D0', pin: PINS[0] });
  assert.deepEqual(d.rows[1].right, { name: 'GND', pin: null }); // not a pin: drawn without a GPIO
  assert.equal(d.rows[3].right.name, 'D10');
  assert.deepEqual(d.other.map((c) => c.name), ['MTDO']);
  // uneven sides leave the short one empty
  const odd = pinRows({ ...XIAO, left: ['D0'], right: ['5V', 'GND'] }, PINS);
  assert.deepEqual(odd.rows.map((r) => [r.left?.name ?? null, r.right?.name ?? null]), [['D0', '5V'], [null, 'GND']]);
});

test('next to a pin: its label and GPIO, not a label that only repeats the number', () => {
  assert.deepEqual(pinWords({ name: 'D4', pin: PINS[1] }), { label: 'SDA', gpio: 'GPIO22' });
  assert.deepEqual(pinWords({ name: 'J1-3', pin: { pin: 'J1-3', gpio: 'GPIO4', label: '4' } }), { label: '', gpio: 'GPIO4' });
  assert.deepEqual(pinWords({ name: 'J2-5', pin: { pin: 'J2-5', gpio: 'GPIO34', label: 'IO34' } }), { label: '', gpio: 'GPIO34' });
  assert.deepEqual(pinWords({ name: 'J3-2', pin: { pin: 'J3-2', gpio: 'GPIO16', label: 'TX' } }), { label: 'TX', gpio: 'GPIO16' });
  assert.deepEqual(pinWords({ name: '5V', pin: PINS[2] }), { label: 'VBUS', gpio: '' });
  assert.deepEqual(pinWords({ name: 'GND', pin: null }), { label: 'ground', gpio: '' });
  assert.deepEqual(pinWords({ name: 'NC', pin: null }), { label: 'not connected', gpio: '' });
  assert.deepEqual(pinWords({ name: 'RUN', pin: { pin: 'RUN' } }), { label: '', gpio: '' });
});

test('only the board’s own pins can be tapped', () => {
  assert.equal(pickable({ name: 'D0', pin: PINS[0] }), true);
  assert.equal(pickable({ name: 'GND', pin: null }), false);
  assert.equal(pickable(null), false);
});
