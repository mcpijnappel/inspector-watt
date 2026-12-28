// Words and helpers the Projects pages share.
import type { Level, Project, Revision } from './api';
import { tabHref } from './router.svelte';

export const BAUDS = [9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600];
export const STATUS_NAMES: Record<Revision['status'], string> = { current: 'current', old: 'old', retired: 'retired' };
/** Where a value comes from, as the controller cards say it: the project's, the revision's, or the controller's own. */
export const LEVEL_NAMES: Record<Level, string> = { project: 'project', revision: 'revision', controller: 'own' };
export const KIND_WORDS = { mcu: 'bare chip', module: 'module', board: 'dev board', generic: 'no library entry' } as const;

export const ma = (ua: number | null | undefined) => (ua == null ? '' : `${+(ua / 1000).toPrecision(3)} mA`);
export const parseNum = (s: string) => parseFloat(s.replace(',', '.'));
export const parseMv = (s: string) => Math.round(parseNum(s) * 1000);
export const hex = (n: number) => '0x' + n.toString(16).toUpperCase().padStart(2, '0');

/** The revision a project page shows: ?rev=<id>, else the current one (the API lists it first). */
export function pickRevision(p: Project, rev: string | null): Revision | null {
  return p.revisions.find((r) => String(r.id) === rev) ?? p.revisions[0] ?? null;
}

/** The revision that is current again when this one is deleted, as the API picks it: the one before it, else the newest;
 *  none when this one isn't current or the others are retired. */
export function currentAfter(p: Project, r: Revision): Revision | null {
  if (r.status !== 'current') return null;
  const old = p.revisions.filter((x) => x.id !== r.id && x.status === 'old').sort((a, b) => b.id - a.id);
  return old.find((x) => x.id < r.id) ?? old[0] ?? null;
}

/** Link to a project's tab, keeping the revision picked. Controllers, sensors and logs are on the Hardware tab. */
export function projectHref(pid: number, tab: 'overview' | 'hardware' | 'sessions' | 'phases' | 'controllers' | 'sensors' | 'logs', rev?: number | null): string {
  return tabHref(pid, tab === 'controllers' || tab === 'sensors' || tab === 'logs' ? 'hardware' : tab, rev);
}

/** A name for the next revision: Rev B after Rev A, 0.4 after 0.3, else "<name> 2". */
export function nextRevisionName(names: string[]): string {
  const last = names[0] ?? 'Rev A';
  const m = /^(.*?)([A-Z])$/.exec(last) ?? /^(.*?)(\d+)$/.exec(last);
  let next = `${last} 2`;
  if (m) next = /\d/.test(m[2]) ? `${m[1]}${Number(m[2]) + 1}` : m[2] === 'Z' ? `${last} 2` : `${m[1]}${String.fromCharCode(m[2].charCodeAt(0) + 1)}`;
  while (names.some((n) => n.toLowerCase() === next.toLowerCase())) next = `${next}'`;
  return next;
}
