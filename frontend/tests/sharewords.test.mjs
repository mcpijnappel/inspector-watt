import assert from 'node:assert/strict';
import { test } from 'node:test';

import { NAME_RE, fmtSpace, otherInstalls, stepLines, testNotes, wherePreview } from '../src/lib/sharewords.ts';

const SMB = { server: 'nas.example', share: 'backups', folder: '', user: 'watt', port: 445 };

test('where the folder will be', () => {
  assert.equal(wherePreview('smb', SMB, 'pi', null), '\\\\nas.example\\backups\\inspector-watt\\pi\\');
  assert.equal(wherePreview('smb', { ...SMB, folder: '/lab\\bench/' }, 'pi', null), '\\\\nas.example\\backups\\lab\\bench\\inspector-watt\\pi\\');
  assert.equal(wherePreview('smb', { ...SMB, share: '' }, 'pi', null), null);
  assert.equal(wherePreview('folder', SMB, 'pc', '/mnt/inspector-watt/share'), '/mnt/inspector-watt/share/inspector-watt/pc/');
  assert.equal(wherePreview('folder', SMB, '', null), 'BACKUP_DIR/inspector-watt/…/');
  assert.equal(wherePreview('none', SMB, 'pi', null), null);
});

test('install names', () => {
  for (const ok of ['pi', 'pc', 'bench-2', 'a_b']) assert.ok(NAME_RE.test(ok), ok);
  for (const bad of ['', 'Pi', '-x', '../x', 'a b', 'x'.repeat(41)]) assert.ok(!NAME_RE.test(bad), bad);
});

test('space', () => {
  assert.equal(fmtSpace(1.24e12), '1.24 TB');
  assert.equal(fmtSpace(812e9), '812 GB');
  assert.equal(fmtSpace(38.4e9), '38.4 GB');
  assert.equal(fmtSpace(64e6), '64 MB');
});

const okTest = {
  ok: true, kind: 'smb', where: '\\\\nas\\b', folder: 'inspector-watt/pi', error: null,
  steps: ['connect', 'space', 'folder', 'write', 'read', 'delete'].map((step) => ({ step, ok: true, ms: 12 })),
  info: { dialect: '3.1.1', encrypted: true, signed: true }, free_bytes: 1.24e12, total_bytes: 3.6e12,
  write_mb_s: 38.2, read_mb_s: 161.4, installs: [{ folder: 'pi', id: 'a', name: 'pi', mine: true }],
};

test('a test that went well', () => {
  const lines = stepLines(okTest);
  assert.deepEqual(lines.map((l) => l.state), ['ok', 'ok', 'ok', 'ok', 'ok', 'ok']);
  assert.equal(lines[0].text, 'Reached the NAS: SMB 3.1.1, encrypted');
  assert.equal(lines[1].value, '1.24 TB of 3.60 TB');
  assert.equal(lines[2].text, "This install's folder: inspector-watt/pi");
  assert.equal(lines[3].value, '8 MB · 38.2 MB/s');
  assert.equal(lines[4].value, '161 MB/s');
  assert.deepEqual(testNotes(okTest), []);
});

test('a login that failed', () => {
  const t = { ...okTest, ok: false, steps: [{ step: 'connect', ok: false, ms: 30, code: 'login' }], info: null,
    error: { code: 'login', message: 'nas refused user watt' } };
  const lines = stepLines(t);
  assert.deepEqual(lines.map((l) => [l.state, l.value]), [['bad', 'refused'], ['todo', 'not tried'], ['todo', 'not tried'],
    ['todo', 'not tried'], ['todo', 'not tried'], ['todo', 'not tried']]);
  assert.equal(lines[0].text, 'Reach the NAS and log in');
});

test('a folder that is another install\'s', () => {
  const t = { ...okTest, kind: 'folder', ok: false, info: { path: '/backup/share', fstype: 'nfs4', source: 'nas:/x', same_disk: false },
    steps: [{ step: 'connect', ok: true, ms: 1 }, { step: 'space', ok: true, ms: 1 }, { step: 'folder', ok: false, ms: 2, code: 'taken' }] };
  const lines = stepLines(t);
  assert.equal(lines[0].text, 'Found the folder: nfs4 (nas:/x)');
  assert.deepEqual(lines[2], { state: 'bad', text: "This install's folder", value: "another install's" });
});

test('notes: slow, not encrypted, same disk; other installs', () => {
  assert.match(testNotes({ ...okTest, write_mb_s: 2 })[0], /Slower than 5 MB\/s: .* 6 min or more/);
  assert.match(testNotes({ ...okTest, info: { ...okTest.info, encrypted: false } })[0], /Not encrypted/);
  assert.match(testNotes({ ...okTest, kind: 'folder', info: { same_disk: true } })[0], /same disk as the recordings/);
  assert.deepEqual(otherInstalls({ ...okTest, installs: [...okTest.installs, { folder: 'pc', name: 'pc', mine: false, last_run: null }] }),
    ['pc (last run never)']);
});
