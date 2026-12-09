import assert from 'node:assert/strict';
import { test } from 'node:test';

import { placedText, sentText } from '../src/lib/bundlewords.ts';

const base = { id: 31, name: 'Soak 24 h', project_id: 4, project_name: 'Weather node', revision_name: 'Rev B', controller_name: 'XIAO 1',
  board: { project: 'Weather node', scratch: false, revision: 'Rev B', controller: 'XIAO 1' } };

test('a recording that found its board says where it is', () => {
  assert.equal(placedText({ ...base, placed: 'matched' }), '“Soak 24 h” is in Weather node › Rev B › XIAO 1.');
  assert.equal(placedText({ ...base, placed: 'matched', controller_name: null, board: { ...base.board, controller: null } }),
    '“Soak 24 h” is in Weather node › Rev B.');
});

test('one under Scratch says which name is missing here', () => {
  const s = { ...base, placed: 'scratch', project_name: 'Scratch', revision_name: 'Scratch', controller_name: null };
  assert.equal(placedText({ ...s, missing: 'project' }),
    '“Soak 24 h” is in Scratch: there\'s no project “Weather node” here. Move it from its page once there is.');
  assert.match(placedText({ ...s, missing: 'revision' }), /no revision “Rev B” in Weather node/);
  assert.match(placedText({ ...s, missing: 'board' }), /no board “XIAO 1” in Weather node › Rev B/);
  assert.equal(placedText({ ...s, missing: null, board: { ...base.board, scratch: true } }), '“Soak 24 h” is in Scratch, as it was.');
  assert.equal(placedText({ ...s, missing: null, board: null }), '“Soak 24 h” is in Scratch.');
});

test('upload progress in one unit', () => {
  assert.equal(sentText(340e6, 702e6), '340 of 702 MB');
  assert.equal(sentText(1.5e6, 9e6), '1.5 of 9.0 MB');
  assert.equal(sentText(0.4e9, 2.3e9), '0.4 of 2.3 GB');
});
