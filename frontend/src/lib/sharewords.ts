// Words for Settings → Backups, the share part (api backups.py): where this install's folder will be, and a Test's
// result as one line per step.

import type { ShareKind, ShareTest, SmbFields } from './api';

/** This install's name, as the api takes it: 1 to 40 of a-z, 0-9, - and _, starting with a letter or digit. */
export const NAME_RE = /^[a-z0-9][a-z0-9_-]{0,39}$/;

/** Bytes -> "1.24 TB", "812 GB", "64 MB". */
export function fmtSpace(b: number): string {
  if (b >= 1e12) return `${(b / 1e12).toFixed(2)} TB`;
  if (b >= 1e9) return `${(b / 1e9).toFixed(b >= 100e9 ? 0 : 1)} GB`;
  return `${Math.round(b / 1e6)} MB`;
}

/** Where this install's folder is (or will be) on the target: \\nas\backups\lab\inspector-watt\pi\ or
 * /mnt/inspector-watt/share/inspector-watt/pi/. Null while the fields say too little. */
export function wherePreview(kind: ShareKind, smb: SmbFields, name: string, hostPath: string | null, base = 'inspector-watt'): string | null {
  if (kind === 'smb') {
    const server = smb.server.trim(), share = smb.share.trim().replace(/^[\\/]+|[\\/]+$/g, '');
    if (!server || !share) return null;
    const folder = smb.folder.trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '').split('/').filter(Boolean);
    return `\\\\${[server, share, ...folder, base, name || '…'].join('\\')}\\`;
  }
  if (kind === 'folder') return `${(hostPath ?? 'BACKUP_DIR').replace(/\/+$/, '')}/${base}/${name || '…'}/`;
  return null;
}

export type StepLine = { state: 'ok' | 'bad' | 'todo'; text: string; value: string };

const ORDER = ['connect', 'space', 'folder', 'write', 'read', 'delete'] as const;
const CODE_WORDS: Record<string, string> = {
  unreachable: "couldn't reach it", login: 'refused', no_share: 'no such share', no_smb3: 'no SMB3', read_only: 'may not write',
  full: 'full', not_set_up: 'not set up', taken: "another install's", not_found: 'not found', bad_path: 'not allowed',
};

/** The Test result, one line per step in order: done, failed (with a word for why) or not tried. */
export function stepLines(t: ShareTest): StepLine[] {
  const by = new Map(t.steps.map((s) => [s.step, s]));
  const failed = t.steps.find((s) => !s.ok);
  const info = t.info ?? {};
  const mb = (n: number | null) => (n == null ? '' : `${n >= 100 ? Math.round(n) : n} MB/s`);
  const out: StepLine[] = [];
  for (const k of ORDER) {
    const s = by.get(k);
    if (k === 'delete' && !s && !failed) continue; // nothing to delete (the write never happened)
    const state: StepLine['state'] = !s ? 'todo' : s.ok ? 'ok' : 'bad';
    const why = s && !s.ok ? CODE_WORDS[s.code ?? ''] ?? 'failed' : state === 'todo' ? 'not tried' : '';
    let text = '', value = '';
    switch (k) {
      case 'connect':
        if (t.kind === 'smb') {
          text = state === 'ok' && info.dialect
            ? `Reached the NAS: SMB ${info.dialect}, ${info.encrypted ? 'encrypted' : 'not encrypted (the NAS doesn\'t offer it)'}`
            : 'Reach the NAS and log in';
        } else {
          text = state === 'ok' ? `Found the folder${info.fstype ? `: ${info.fstype}${info.source ? ` (${info.source})` : ''}` : ''}` : 'Find the folder';
        }
        value = state === 'ok' ? `${s!.ms} ms` : why;
        break;
      case 'space':
        text = t.kind === 'folder' ? 'Free in the folder' : 'Free on the share';
        value = state === 'ok' && t.free_bytes != null && t.total_bytes != null ? `${fmtSpace(t.free_bytes)} of ${fmtSpace(t.total_bytes)}` : why;
        break;
      case 'folder':
        text = state === 'ok' ? `This install's folder: ${t.folder}` : "This install's folder";
        value = why;
        break;
      case 'write':
        text = state === 'ok' ? 'Wrote a test file' : 'Write a test file';
        value = state === 'ok' ? `8 MB · ${mb(t.write_mb_s)}` : why;
        break;
      case 'read':
        text = state === 'ok' ? 'Read it back, same bytes' : 'Read it back';
        value = state === 'ok' ? mb(t.read_mb_s) : why;
        break;
      case 'delete':
        text = state === 'ok' ? 'Deleted it' : 'Delete it';
        value = why;
        break;
    }
    out.push({ state, text, value });
  }
  return out;
}

/** A note on what the Test found that isn't an error: slow, not encrypted, on the recordings' own disk. */
export function testNotes(t: ShareTest): string[] {
  const out: string[] = [];
  const slow = Math.min(t.write_mb_s ?? Infinity, t.read_mb_s ?? Infinity);
  if (t.ok && slow < 5) {
    out.push(`Slower than 5 MB/s: an hour of detail recording (about 700 MB) takes ${Math.ceil(700 / slow / 60)} min or more to back up.`);
  }
  if (t.ok && t.kind === 'smb' && t.info && t.info.encrypted === false) {
    out.push('Not encrypted: the NAS doesn\'t offer SMB encryption. Turn it on there if your network isn\'t only yours.');
  }
  if (t.ok && t.kind === 'folder' && t.info?.same_disk) {
    out.push('This folder is on the same disk as the recordings: it doesn\'t survive a dead disk or SD card. Mount a NAS share or USB disk there (setup.sh share).');
  }
  return out;
}

/** "pc (last run 8 Dec 03:00)" for the other installs a Test saw on the share. */
export function otherInstalls(t: ShareTest): string[] {
  return t.installs.filter((i) => !i.mine).map((i) => {
    const when = i.last_run ? new Date(i.last_run).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : 'never';
    return `${i.name} (last run ${when})`;
  });
}
