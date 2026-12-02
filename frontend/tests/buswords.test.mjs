// The check of the analyzer's wires in words (lib/buswords.ts): the guide's results, what's warned about, what a session says.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { chName, results, sessionWarnings, swapped, swappedText, warnings } from '../src/lib/buswords.ts';

const i2c = (state, more = {}) => ({ state, sda: 'D1', scl: 'D0', fits: 21, messages: 22, seen: 7, need: 20, idle_s: 0.2, ...more });
const uart = (state, more = {}) => ({ state, pin: 'D2', use: 'main', baud: 115200, recent_bytes: 200, readable: 0.31, ...more });

test('channels are stored D0-D7 and shown as on the analyzer', () => {
  assert.deepEqual(['D0', 'D7', 'off', 'D10', 'ch 1'].map(chName), ['ch 0', 'ch 7', 'off', 'D10', 'ch 1']);
});

test('the guide shows every result in words', () => {
  const texts = Object.fromEntries(['ok', 'swapped', 'nonsense', 'quiet', 'checking', 'off'].map((s) => [s, results({ i2c: i2c(s) })[0]]));
  assert.equal(texts.ok.text, '✓ 21 of 22 messages fit');
  assert.equal(texts.ok.channels, 'ch 1 (SDA), ch 0 (SCL)');
  assert.equal(texts.swapped.text, 'SDA and SCL look swapped: 21 of 22 messages fit the other order');
  assert.equal(texts.checking.text, 'Checking: 7 of 20 messages so far');
  assert.deepEqual(Object.values(texts).map((r) => r.tone), ['ok', 'warn', 'warn', '', '', '']);
  assert.ok(Object.values(texts).every((r) => r.text));
  assert.equal(results({ uart0: uart('ok', { readable: 1 }) })[0].text, '✓ Readable text, 100 %');
  assert.equal(results({ uart0: uart('unreadable') })[0].text, 'Not readable: 31 % of it is text, at 115200 baud');
  assert.match(results({ uart0: uart('unreadable', { readable: null }) })[0].text, /when it last talked/);
  assert.match(results({ uart0: uart('off', { use: 'bus' }) })[0].text, /isn’t checked/);
  assert.deepEqual(results({ i2c: i2c('ok'), uart0: uart('ok') }).map((r) => r.label), ['I2C', 'UART']);
  assert.deepEqual(results(null), []);
});

test('only swapped wires and an unreadable log are warned about', () => {
  for (const s of ['ok', 'nonsense', 'quiet', 'checking', 'off'])
    assert.deepEqual(warnings({ i2c: i2c(s), uart0: uart(s) }), { swapped: null, unreadable: null });
  assert.equal(warnings({ i2c: i2c('swapped') }).swapped.sda, 'D1');
  assert.equal(warnings({ uart0: uart('unreadable') }).unreadable.pin, 'D2');
  assert.deepEqual(warnings(null), { swapped: null, unreadable: null });
});

test('Swap names both channels: pressed twice (two windows) it is still swapped once', () => {
  const i = i2c('swapped', { sda: 'D0', scl: 'D1' });
  assert.equal(swappedText(i), 'Channel 0 behaves like the clock and channel 1 like the data.');
  assert.deepEqual(swapped(i), { i2c_sda: 'D1', i2c_scl: 'D0' });
  assert.deepEqual(swapped(i), swapped(i));
});

test('a session says what looked wrong when it was recorded, and nothing otherwise', () => {
  const ch = (sda, scl) => [{ channel: sda, signal: 'i2c_sda', label: 'I2C SDA' }, { channel: scl, signal: 'i2c_scl', label: 'I2C SCL' }];
  const clock = (t) => `at ${t}`;
  const w = (check, changes) => ({ channels: ch('D1', 'D0'), check, ...(changes ? { changes } : {}) });
  for (const none of [null, undefined, w({}), w({ i2c: i2c('ok'), uart0: uart('ok') }), w({ i2c: i2c('nonsense') }), w({ i2c: i2c('checking') })])
    assert.deepEqual(sessionWarnings(none, clock), []);
  assert.deepEqual(sessionWarnings(w({ i2c: i2c('swapped') }), clock), ['When this was recorded, I2C SDA and SCL looked swapped: its bus messages are not reliable.']);
  const [text] = sessionWarnings(w({ i2c: i2c('swapped') }, [{ t: 5, channels: ch('D1', 'D0') }, { t: 9, channels: ch('D0', 'D1') }]), clock);
  assert.match(text, /changed in the settings at at 9: its bus messages from before that/);
  assert.match(sessionWarnings(w({ i2c: i2c('swapped') }, [{ t: 5, channels: [] }]), clock)[0], /its bus messages are not reliable/); // another channel
  assert.deepEqual(sessionWarnings(w({ uart0: uart('unreadable') }), clock), ["When this was recorded, the log on ch 2 wasn't readable text (at 115200 baud)."]);
});
