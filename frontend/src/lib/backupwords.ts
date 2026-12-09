// Words for Settings → Backups, backing up (api backuprun.py): a run as one line of the Last runs table, what a run is
// doing now, when the next one is, and what deleting a recording does to its copy on the share.

import type { BackupReport, BackupRun, Computer } from './api';

// (no imports of other words modules: the tests load this file straight into Node)
const hhmm = (unix: number) => {
  const d = new Date(unix * 1000);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
};
/** Seconds -> "41 s", "3 min", "1 h 12 min" (as computerwords.roughly). */
function roughly(s: number): string {
  if (s < 1.5) return '1 s';
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return m ? `${h} h ${m} min` : `${h} h`;
}
/** Bytes -> "1.24 TB", "812 GB", "64 MB" (as sharewords.fmtSpace). */
function fmtSpace(b: number): string {
  if (b >= 1e12) return `${(b / 1e12).toFixed(2)} TB`;
  if (b >= 1e9) return `${(b / 1e9).toFixed(b >= 100e9 ? 0 : 1)} GB`;
  return `${Math.round(b / 1e6)} MB`;
}

const TRIGGER: Record<string, string> = {
  manual: 'Back up now', after_recording: 'After a recording', schedule: 'Schedule', retry: 'Tried again',
  before_update: 'Before an update', before_reboot: 'Before a restart', before_poweroff: 'Before a shutdown',
};

/** Why a run ran, in words. */
export function triggerWord(t: string | null | undefined): string {
  return (t && TRIGGER[t]) ?? 'Backup';
}

/** Bytes -> "812 kB", "212 MB", "1.8 TB". */
export function size(b: number): string {
  return b < 1e6 ? `${Math.max(1, Math.round(b / 1e3))} kB` : fmtSpace(b);
}

const day = (unix: number) => new Date(unix * 1000).toDateString();

/** Unix time -> "03:00 today", "03:00 yesterday", "03:00 tomorrow" or "9 Dec 03:00" (local time). */
export function when(unix: number, now = Date.now() / 1000): string {
  const t = hhmm(unix);
  if (day(unix) === day(now)) return `${t} today`;
  if (day(unix) === day(now - 86400)) return `${t} yesterday`;
  if (day(unix) === day(now + 86400)) return `${t} tomorrow`;
  return `${new Date(unix * 1000).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })} ${t}`;
}

const n = (k: number, one: string, many = `${one}s`) => `${k} ${k === 1 ? one : many}`;

/** What a run did: "Schedule · 2 recordings, settings · waited 1 h 12 min for a recording". */
export function runWhat(r: BackupRun): string {
  const did = [
    r.written ? n(r.written, 'recording') : '',
    r.small ? `${n(r.small, 'recording')} updated` : '',
    r.snapshot ? 'settings' : '',
    r.binned ? `${r.binned} to the bin` : '',
    r.expired ? `${r.expired} emptied from the bin` : '',
  ].filter(Boolean);
  const parts = [triggerWord(r.trigger), did.length ? did.join(', ') : r.result === 'failed' ? '' : 'nothing new'];
  if (r.waited_s >= 60) parts.push(`waited ${roughly(r.waited_s)} for a recording`);
  return parts.filter(Boolean).join(' · ');
}

/** Its result: a state for the dot and a word, so it's never colour alone. */
export function runResult(r: BackupRun): { state: 'ok' | 'warn' | 'bad' | ''; text: string } {
  if (r.result === 'ok') return { state: 'ok', text: 'OK' };
  if (r.result === 'partial') return { state: 'warn', text: n(r.errors.length, 'error') };
  if (r.result === 'failed') return { state: 'bad', text: 'Failed' };
  return { state: '', text: 'Running' };
}

/** How long it took ("41 s"), or "–" while it runs. */
export function took(r: BackupRun): string {
  return r.finished == null ? '–' : roughly(r.finished - r.started);
}

/** Its errors, one line each: the run's own, then each recording's ("#41: …"). */
export function runErrors(r: BackupRun): string[] {
  return [...(r.error ? [r.error.message] : []), ...r.errors.map((e) => `#${e.id}: ${e.message}`)];
}

/** What a run is doing now, or null when none runs. */
export function statusLine(r: BackupReport): string | null {
  if (r.phase === 'idle') return null;
  if (r.phase === 'waiting') return 'Waiting for the recording to end: a backup never slows one down';
  const p = r.progress;
  switch (p.step) {
    case 'snapshot': return 'Writing the settings';
    case 'bin': return "Emptying what's over a day old from the bin";
    case 'small': return `Updating recording #${p.id}`;
    case 'recordings': return `Backing up recording ${p.n} of ${p.of} · ${size(p.done ?? 0)} of ${size(p.total ?? 0)}`;
    default: return 'Starting…';
  }
}

/** 0…1 while bundles are written, else null. */
export function progress(r: BackupReport): number | null {
  const p = r.progress;
  return r.phase === 'running' && p.step === 'recordings' && p.total ? Math.min(1, (p.done ?? 0) / p.total) : null;
}

/** When the next run is: "Next: 03:00 tomorrow". */
export function nextWords(r: BackupReport, now = Date.now() / 1000): string | null {
  if (!r.next) return null;
  const at = when(r.next.at, now);
  if (r.next.why === 'retry') return `Tries again at ${at}`;
  if (r.next.why === 'after_recording') return r.recording ? 'Next: once the recording ends' : `Next: ${at}, after the last recording`;
  return `Next: ${at}`;
}

/** The recordings not on the share yet: "Waiting: 1 recording (680 MB)". */
export function pendingWords(r: BackupReport): string | null {
  const p = r.pending;
  return p.recordings ? `Not on the share yet: ${n(p.recordings, 'recording')} (${size(p.bytes)})` : null;
}

/** For a delete: what happens to the recording's copy on the share (null: backups off, or a Scratch one). */
export function binNote(b: Computer['backup'] | undefined, scratch: boolean, archived = false): string | null {
  if (!b || (!archived && (!b.enabled || scratch))) return null;
  const what = archived ? 'Its archived copy on the share' : 'Its copy on the backup share';
  return b.bin_days > 0 ? `${what} stays a day, to undo the delete (Settings → Backups → Import… → Deleted).` : `${what} is deleted too.`;
}

/** The line in Settings → Health: {text, state}. */
export function healthLine(b: Computer['backup'] | undefined, now = Date.now() / 1000): { text: string; state: 'ok' | 'warn' | 'off' | '' } {
  if (!b || !b.enabled) return { text: 'off', state: 'off' };
  if (b.phase === 'running') return { text: 'backing up now', state: '' };
  if (b.phase === 'waiting') return { text: 'waiting for the recording to end', state: '' };
  if (b.failed) return { text: `last run failed: ${b.failed.message}`, state: 'warn' };
  return b.last_good ? { text: `last good ${when(b.last_good, now)}`, state: 'ok' } : { text: 'no backup yet', state: '' };
}
