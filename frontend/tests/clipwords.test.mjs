import assert from 'node:assert/strict';
import { test } from 'node:test';

import { goesOn, movesText, readsText } from '../src/lib/clipwords.ts';

test('what a channel reads, in words', () => {
  assert.deepEqual(readsText({ signal: 'i2c_sda', reads: 'ok' }), { text: '✓ data', tone: 'ok' });
  assert.deepEqual(readsText({ signal: 'i2c_scl', reads: 'ok' }), { text: '✓ clock', tone: 'ok' });
  assert.deepEqual(readsText({ signal: 'uart0_rx', reads: 'ok' }), { text: '✓ text', tone: 'ok' });
  assert.deepEqual(readsText({ signal: 'i2c_sda', reads: 'swapped' }), { text: 'looks swapped', tone: 'warn' });
  assert.deepEqual(readsText({ signal: 'uart0_rx', reads: 'unreadable' }), { text: 'not readable', tone: 'warn' });
  assert.deepEqual(readsText({ signal: 'spi_clk', reads: null }), { text: '', tone: '' }); // nothing checks SPI
});

test('which clips to move', () => {
  const one = movesText([{ channel: 'D1', name: 'ch 1 (SDA)', from: 'D4', to: 'J1-3' }]);
  assert.equal(`${one.head} ${one.list.join(', ')}.`, 'Move 1 clip: ch 1 (SDA) from D4 to J1-3.');
  assert.equal(movesText([{ name: 'a', from: '1', to: '2' }, { name: 'b', from: '3', to: '4' }]).head, 'Move 2 clips:');
});

test('where a clip goes, or why that is not known', () => {
  assert.equal(goesOn({ at: 'J1-3', use: null }, true), 'J1-3');
  assert.equal(goesOn({ at: null, use: null }, true), 'not used here'); // the map lacks that signal
  assert.equal(goesOn({ at: null, use: null }, false), '–'); // no map: nothing to say
});
