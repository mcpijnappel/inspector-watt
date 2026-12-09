// What Settings → Backups → Restore and import says (api restore.py, docs/backups.md "Restore").

import type { RestoreHere, RestoreJob, RestoreMode, ShareFolder, ShareFolderDetail, ShareItem, ShareSnapshot, ShareWhere } from './api';
// with .ts, so node --test (the word tests) can load it too
import { size, when } from './backupwords.ts';

const n = (k: number, one: string, many = `${one}s`) => `${k} ${k === 1 ? one : many}`;
const unix = (iso: string) => Date.parse(iso) / 1000;
const sz = (b: number) => (b > 0 ? size(b) : '0 MB');
/** "v1.4.0", but "dev" (a build from source) as it is. */
const ver = (v: string) => (/^\d/.test(v) ? `v${v}` : v);
const join = (xs: string[]) => (xs.length > 1 ? `${xs.slice(0, -1).join(', ')} and ${xs.at(-1)}` : xs[0]);

/** The three kinds of recordings in an install's folder, as the tabs say them. */
export const WHERE_WORD: Record<ShareWhere, string> = { recordings: 'Backed up', archive: 'Archived', bin: 'Deleted' };
/** What each kind is, in one line. */
export const WHERE_HINT: Record<ShareWhere, string> = {
  recordings: 'A copy of a recording that install still has.',
  archive: 'Its full-rate files left that computer: the share holds the only full copy.',
  bin: 'Deleted on that install today: its copy stays a day, to undo the delete.',
};

/** An ISO time as "9 Dec 03:00", "03:00 today" (local time). */
export function at(iso: string | null | undefined, now = Date.now() / 1000): string {
  return iso ? when(unix(iso), now) : 'never';
}

/** The facts of an install folder in the list: "v1.4.0 · last run 03:00 today", "settings 03:00 today", "41 backed up · 38 GB", … */
export function installFacts(i: ShareFolder, now = Date.now() / 1000): string[] {
  const out = [`${i.version ? `${ver(i.version)} · ` : ''}last run ${at(i.last_run, now)}`];
  out.push(i.newest ? `settings ${at(i.newest.at, now)}` : 'no settings (archive only)');
  if (i.recordings.n) out.push(`${i.recordings.n} backed up · ${size(i.recordings.bytes)}`);
  if (i.archive.n) out.push(`${i.archive.n} archived · ${size(i.archive.bytes)}`);
  if (i.bin.n) out.push(`${i.bin.n} deleted · ${size(i.bin.bytes)}`);
  if (!i.recordings.n && !i.archive.n && !i.bin.n) out.push('no recordings');
  if (i.unreadable) out.push(`${i.unreadable} can't be read`);
  return out;
}

/** A snapshot in the picker: "03:00 today · newest", "2 Dec 21:14 · before an update (v1.3.2)". */
export function snapshotLabel(s: ShareSnapshot, newest: boolean, now = Date.now() / 1000): string {
  const bits = [at(s.at, now)];
  if (newest) bits.push('newest');
  if (s.before_update) bits.push(`before an update${s.app ? ` (${ver(s.app)})` : ''}`);
  else if (s.app) bits.push(ver(s.app));
  return bits.join(' · ');
}

/** "This install isn't empty: 2 projects and 14 recordings." (null: it is). */
export function notEmptyText(h: RestoreHere | undefined): string | null {
  if (!h || h.empty) return null;
  const parts = [h.projects ? n(h.projects, 'project') : '', h.recordings ? n(h.recordings, 'recording') : '',
    h.library ? n(h.library, 'library entry', 'library entries') + ' of its own' : ''].filter(Boolean);
  return `This install isn't empty: it has ${join(parts)}.`;
}

/** What Restore… would bring, for the dialog: a line each, with a smaller line under it. */
export function modeLines(d: ShareFolderDetail, mode: RestoreMode): { text: string; sub?: string }[] {
  const whole = d.items.filter((i) => i.where === 'recordings');
  const arch = d.items.filter((i) => i.where === 'archive');
  if (mode === 'settings') return [{ text: 'Projects, revisions, boards, library, profiles, presets, settings and agent tokens',
    sub: 'Recordings here stay, linked again to their project by name (else Scratch).' }];
  if (mode === 'missing') {
    const miss = d.items.filter((i) => i.where !== 'bin' && !i.here);
    return [{ text: miss.length ? `${n(miss.length, 'recording')} that aren't here` : 'Every recording there is here already',
      sub: miss.length ? `${size(miss.reduce((a, i) => a + i.bytes, 0))} on the share. Nothing here changes.` : undefined }];
  }
  const out: { text: string; sub?: string }[] = [];
  out.push(d.newest ? { text: 'Settings', sub: 'Projects, boards, library, profiles, presets, settings, agent tokens' }
    : { text: 'No settings on the share (archive only)', sub: 'The archived recordings come back under Scratch.' });
  if (whole.length) out.push({ text: `${n(whole.length, 'recording')} whole`, sub: `${size(whole.reduce((a, i) => a + i.raw_bytes + i.rows_bytes, 0))} to copy here` });
  if (arch.length) out.push({ text: `${arch.length} archived, as archived`, sub: `Rows and summaries only (${size(arch.reduce((a, i) => a + i.rows_bytes, 0))}); zoom in and Fetch back read the share` });
  return out;
}

/** The one line under a recording in the picker: board, when, how long, deleted when. */
export function itemSub(i: ShareItem, now = Date.now() / 1000): string[] {
  const b = i.board;
  const board = !b ? 'no board' : b.scratch ? 'Scratch' : [b.project, b.revision].filter(Boolean).join(' · ');
  const out = [board, `${at(i.started_at, now)} · ${hoursText(i.hours)}`];
  if (i.deleted_at) out.push(`deleted ${at(i.deleted_at, now)}`);
  if (i.here) out.push('here already');
  return out;
}

/** A length: "2 min", "1.0 h", "24 h". */
export function hoursText(h: number): string {
  if (h < 1 / 60) return `${Math.max(1, Math.round(h * 3600))} s`;
  if (h < 1) return `${Math.round(h * 60)} min`;
  return h < 10 ? `${h.toFixed(1)} h` : `${Math.round(h)} h`;
}

/** "Import 2 (732 MB)". */
export function importLabel(picked: ShareItem[]): string {
  return picked.length ? `Import ${picked.length} (${size(picked.reduce((a, i) => a + i.bytes, 0))})` : 'Import';
}

/** What the running job is at, in one line. */
export function progressLine(j: RestoreJob): string {
  if (j.progress.waiting) return 'Waiting for the recording to end…';
  if (j.step === 'clearing') return "Deleting what's on this install…";
  if (j.step === 'settings') return 'Settings…';
  const what = j.kind === 'import' ? 'Importing' : 'Recordings';
  const name = j.progress.name ? ` · “${j.progress.name}”` : '';
  return `${what} ${Math.min(j.done + 1, j.n)} of ${j.n} · ${sz(j.done_bytes + (j.progress.done ?? 0))} of ${sz(j.total_bytes)}${name}`;
}

/** 0..1 for the bar (by size: a whole recording takes longer than an archived one). */
export function progressFraction(j: RestoreJob): number {
  if (!j.total_bytes) return j.n ? j.done / j.n : 0;
  return Math.min(1, (j.done_bytes + (j.progress.done ?? 0)) / j.total_bytes);
}

/** The title of the card while it runs, or how the last one ended: {text, state}. */
export function resultLine(j: RestoreJob): { text: string; state: 'ok' | 'warn' | 'bad' | 'busy' } {
  const from = `from ${j.folder}`;
  if (j.result === null) return { text: `${j.kind === 'import' ? 'Importing' : 'Restoring'} ${from}`, state: 'busy' };
  if (j.result === 'failed') return { text: `${j.kind === 'import' ? 'Import' : 'Restore'} ${from} failed`, state: 'bad' };
  if (j.result === 'stopped') return { text: `Stopped at ${j.done} of ${j.n}`, state: 'warn' };
  return { text: `${j.kind === 'import' ? 'Imported' : 'Restored'} ${from}`, state: j.result === 'ok' ? 'ok' : 'warn' };
}

/** The sentence under it once it's done. */
export function doneText(j: RestoreJob): string {
  if (j.result === 'failed') return `${j.error ?? 'It failed.'} What's in stays; Go on tries the rest again.`;
  if (j.result === 'stopped') return "What's in stays. Go on brings the rest.";
  let s: string;
  if (j.kind === 'import') s = `${n(j.done, 'recording')} imported.`;
  else {
    const archived = Math.min(j.archived, j.done);
    const whole = j.done - archived;
    const parts = [j.settings ? 'the settings' : '', whole ? n(whole, 'recording') : '', archived ? `${archived} archived` : ''].filter(Boolean);
    const one = parts.length === 1 && !j.settings && j.done === 1;
    s = parts.length ? `${join(parts).replace(/^./, (c) => c.toUpperCase())} ${one ? 'is' : 'are'} back.` : 'Nothing needed restoring.';
  }
  if (j.taken_over) s += ` This install backs up into ${j.folder}'s folder from now on.`;
  if (j.settings?.to_scratch) s += ` ${n(j.settings.to_scratch, 'recording')} went to Scratch: those settings have no project of that name.`;
  if (j.failed.length) {
    s += ` ${n(j.failed.length, 'recording')} couldn't be ${j.kind === 'import' ? 'imported' : 'restored'}: ` +
      `${j.failed.map((f) => `${f.title} (${f.message})`).join('; ')}.`;
  }
  return s;
}

/** Why Restore… or Import… can't start now (null: they can). */
export function blockedWhy(recording: boolean, running: boolean): string | null {
  if (running) return 'A restore or import is running.';
  if (recording) return 'A recording is running: restore and import wait until it has stopped.';
  return null;
}
