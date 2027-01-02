// What the kinds of events are called (lib/eventwords.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { eventWords } from '../src/lib/eventwords.ts';

test('events in words: the board is the board', () => {
  assert.equal(eventWords('power_on'), 'power on');
  assert.equal(eventWords('dut_restore'), 'board power restored');
  assert.equal(eventWords('dut_not_restored'), 'board power not restored');
  assert.equal(eventWords('dut_kept'), 'board power unchanged');
  assert.equal(eventWords('dut_something_new'), 'board something new');
});
