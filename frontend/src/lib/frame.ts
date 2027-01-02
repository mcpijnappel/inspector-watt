// Which parts of the frame show (docs/design.md, Layout), and the words in its session list. Without a browser, so it can
// be tested: lib/frame.svelte.ts feeds it the window and the route.
import type { SessionSummary } from './api';
import { archivedOf } from './archivewords.ts';
import { findingText } from './findings.ts';
import type { Route } from './router.svelte';

/** From this window width the second column is open next to the page; below it the session list slides over the page. */
export const WIDE = 1400;
/** Up to this width it's a phone: the menu is a bar at the bottom. The same number as in the components' media queries. */
export const PHONE = 720;

/** What the second column holds: the project's sessions, Live's bench controls, or nothing (the page gets the width). */
export type ColumnKind = 'sessions' | 'bench' | null;

/** onBench: the project's board is on the bench (else its Live tab only says so). */
export function columnFor(r: Pick<Route, 'name'> & { tab?: string }, onBench: boolean): ColumnKind {
  if (r.name === 'session') return 'sessions'; // Compare has its own two session pickers and needs the width
  return r.name === 'project' && r.tab === 'live' && onBench ? 'bench' : null;
}

export type Shown = {
  /** The column stands next to the page (then it has the project's name, REC and the bench, and there is no top row). */
  column: boolean;
  /** The top row has a button that brings the column back. */
  button: boolean;
};

export function shownFor(kind: ColumnKind, w: { wide: boolean; phone: boolean; folded: boolean }): Shown {
  if (!kind) return { column: false, button: false };
  const column = w.wide && !w.folded;
  // a phone has Sessions in its bar; without the column Live has its controls above the chart
  return { column, button: !column && !w.phone && (kind === 'sessions' || w.wide) };
}

export type State = { word: string; tone: 'rec' | 'warn' | 'arch' };

/** What's to say about a session next to its name; nothing for one that just ended. */
export function stateOf(s: Pick<SessionSummary, 'id' | 'status' | 'config'>, recordingId?: number): State | null {
  if (s.status === 'running') return { word: s.id === recordingId ? 'recording' : 'running', tone: 'rec' };
  if (s.status === 'interrupted') return { word: 'interrupted', tone: 'warn' };
  return archivedOf(s.config) ? { word: 'archived', tone: 'arch' } : null;
}

/** The sessions of a project that match a search: in the name, the notes or the first finding, or by number ("53", "#53"). */
export function found<S extends Pick<SessionSummary, 'id' | 'name' | 'notes' | 'project_id' | 'finding'>>(all: S[], projectId: number | null, query = ''): S[] {
  const q = query.trim().toLowerCase();
  const nr = /^#?(\d+)$/.exec(q)?.[1];
  return all.filter((s) => s.project_id === projectId && (!q || `${s.name} ${s.notes} ${findingText(s.finding)}`.toLowerCase().includes(q) || String(s.id) === nr));
}

/** Where the arrow keys go in a list of n: up, down, the first, the last; null for any other key. */
export function step(key: string, at: number, n: number): number | null {
  if (!n) return null;
  if (key === 'Home') return 0;
  if (key === 'End') return n - 1;
  if (key === 'ArrowDown') return at < 0 ? 0 : Math.min(n - 1, at + 1);
  if (key === 'ArrowUp') return at < 0 ? n - 1 : Math.max(0, at - 1);
  return null;
}
