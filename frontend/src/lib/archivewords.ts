// What the archive says (api archive.py, docs/backups.md "The archive"): the marks in the Sessions list, why a
// recording can't go, the Archive button's words, the busy line and the recent steps in Settings → Backups.

import type { ArchiveBusy, ArchiveLogEntry, ArchivedMark } from './api';

/** The archive's mark in a session's config, or null when its full-rate files are here. */
export function archivedOf(config: Record<string, unknown> | null | undefined): ArchivedMark | null {
  const a = config?.archived;
  return a && typeof a === 'object' ? (a as ArchivedMark) : null;
}

/** Marked Keep on this computer (the pin in the Sessions list). */
export function isKept(config: Record<string, unknown> | null | undefined): boolean {
  return config?.keep === true;
}

/** "1.4 GB", "350 MB", "12 kB" (powers of 1000, as the disk warning says it). */
export function gb(bytes: number): string {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(bytes >= 1e10 ? 0 : 1)} GB`;
  if (bytes >= 1e6) return `${Math.round(bytes / 1e6)} MB`;
  return `${Math.max(0, Math.round(bytes / 1e3))} kB`;
}

export type Archivable = { id: number; status: string; config: Record<string, unknown>; project_id?: number | null; raw_bytes?: number | null };

/** Why a recording can't be archived now (null: it can). The api checks the same. */
export function whyNot(s: Archivable, scratchId: number | null | undefined): string | null {
  if (archivedOf(s.config)) return "It's archived already.";
  if (s.status === 'running') return "It's recording.";
  if (scratchId != null && s.project_id === scratchId) return 'Scratch recordings never go to the share: move it to a project first.';
  if (isKept(s.config)) return "It's pinned: Keep on this computer.";
  if (!s.raw_bytes) return 'It has no full-rate files to move.';
  return null;
}

/** "Archive 3 (frees 2.1 GB)" for the bar under the Sessions list. */
export function archiveLabel(n: number, bytes: number): string {
  return `Archive ${n}${bytes > 0 ? ` (frees ${gb(bytes)})` : ''}`;
}

/** "Archive the oldest 3 recordings (frees about 4.2 GB)", next to the disk warning. */
export function oldestLabel(n: number, bytes: number): string {
  return `Archive the oldest ${n === 1 ? 'recording' : `${n} recordings`} (frees about ${gb(bytes)})`;
}

const OP: Record<string, string> = { archive: 'Archiving', fetch: 'Fetching back', step_down: 'Dropping the 10 ms summary of' };
const STEP: Record<string, string> = {
  looking: 'looking on the share', checking: 'checking the copy on the share', renaming: 'moving it to archive/',
  writing: 'writing it to the share', dropping: 'deleting the files here', copying: 'copying it back', rows: 'adding its rows',
  waiting: 'waiting for the recording to end', summary: '',
};

/** "Archiving “Soak 24 h”: writing it to the share, 340 of 702 MB". */
export function busyText(b: ArchiveBusy): string {
  const head = `${OP[b.op] ?? 'Working on'} “${b.name}”`;
  if (b.op === 'step_down') return b.total ? `${head}: hour ${Math.min(b.done + 1, b.total)} of ${b.total}` : head;
  const step = STEP[b.step] ?? b.step;
  const bytes = (b.step === 'writing' || b.step === 'copying') && b.total > 0 ? `, ${gb(b.done)} of ${gb(b.total)}` : '';
  return `${head}${step ? `: ${step}` : ''}${bytes}`;
}

/** One line of the recent steps: what, of which recording, and how it went (in words, never colour alone). */
export function logLine(e: ArchiveLogEntry): { text: string; state: 'ok' | 'warn' | 'bad'; result: string } {
  const what = e.op === 'fetch' ? 'Fetched back' : e.op === 'step_down' ? 'Kept only the 1 s summary of' : 'Archived';
  const who = e.name ? `“${e.name}”` : `#${e.id}`;
  const by = e.trigger === 'auto' ? ' (disk low)' : '';
  if (e.result === 'ok') return { text: `${what} ${who}${e.bytes ? `, ${gb(e.bytes)}` : ''}${by}`, state: 'ok', result: 'Done' };
  const verb = e.op === 'fetch' ? 'Fetch back' : e.op === 'step_down' ? 'Step-down' : 'Archive';
  return { text: `${verb} ${who}${by}: ${e.message}`, state: e.result === 'skipped' ? 'warn' : 'bad',
           result: e.result === 'skipped' ? 'Not now' : 'Failed' };
}

export type Place = 'all' | 'here' | 'archived';

/** The Sessions list filter: on this computer, or archived. */
export function inPlace(config: Record<string, unknown>, place: Place): boolean {
  return place === 'all' || (place === 'archived') === !!archivedOf(config);
}
