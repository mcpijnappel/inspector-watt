// Minimal hash router. Everything lives in a project:
//   #/p/3/overview | live | sessions | hardware?rev=5 | phases
//   #/p/3/sessions/14, #/p/3/compare?a=14:12&b=14:13, #/p/3/setup?rev=5 (the guided setup of a revision, #104)
// and outside one: #/projects (All projects), #/library/<tab>, #/settings/<section>, #/settings/instruments/<id> (an instrument's guide; "start": "What is on your bench?"). Anything else (#/, old addresses such as #/live or
// #/sessions/14) is the landing page, which picks a project (lib/landing.ts); old addresses are not redirected.

export const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'live', label: 'Live' },
  { id: 'sessions', label: 'Sessions' },
  { id: 'hardware', label: 'Hardware' },
  { id: 'phases', label: 'Phases' },
] as const;
export type Tab = (typeof TABS)[number]['id'];
const isTab = (s: string | undefined): s is Tab => TABS.some((t) => t.id === s);

export type Route =
  | { name: 'project'; id: number; tab: Tab; query: URLSearchParams }
  | { name: 'session'; id: number; session: number; query: URLSearchParams }
  | { name: 'compare'; id: number; query: URLSearchParams }
  | { name: 'setup'; id: number; query: URLSearchParams }
  | { name: 'projects'; query: URLSearchParams }
  | { name: 'library'; tab?: string; query: URLSearchParams }
  | { name: 'settings'; section?: string; item?: string; query: URLSearchParams }
  | { name: 'landing'; query: URLSearchParams };

const num = (s: string | undefined) => (s && /^\d+$/.test(s) ? Number(s) : null);

function parse(hash: string): Route {
  const [path, qs = ''] = hash.replace(/^#\/?/, '').split('?');
  const query = new URLSearchParams(qs);
  const parts = path.split('/').filter(Boolean);
  const pid = parts[0] === 'p' ? num(parts[1]) : null;
  if (pid != null) {
    const sid = parts[2] === 'sessions' ? num(parts[3]) : null;
    if (sid != null) return { name: 'session', id: pid, session: sid, query };
    if (parts[2] === 'compare') return { name: 'compare', id: pid, query };
    if (parts[2] === 'setup') return { name: 'setup', id: pid, query };
    if (parts[2] == null || isTab(parts[2])) return { name: 'project', id: pid, tab: (parts[2] as Tab) ?? 'overview', query };
  }
  if (parts[0] === 'projects' && parts.length === 1) return { name: 'projects', query };
  if (parts[0] === 'library') return { name: 'library', tab: parts[1], query };
  if (parts[0] === 'settings') return { name: 'settings', section: parts[1], item: parts[2], query };
  return { name: 'landing', query };
}

/** The tab a route belongs to (a session and Compare sit under Sessions, the setup guide under Overview); null outside a project. */
export function tabOf(r: Route): Tab | null {
  return r.name === 'project' ? r.tab : r.name === 'session' || r.name === 'compare' ? 'sessions' : r.name === 'setup' ? 'overview' : null;
}

const LAST = 'iw.lastProject';

class Router {
  route = $state<Route>(parse(location.hash));
  /** The project open now; outside a project (Library, Settings, All projects) the one opened last. */
  projectId = $state<number | null>(null);

  constructor() {
    try {
      this.projectId = num(localStorage.getItem(LAST) ?? undefined);
    } catch { /* storage blocked */ }
    this.remember();
    window.addEventListener('hashchange', () => {
      this.route = parse(location.hash);
      this.remember();
    });
  }

  /** Whether the route is inside a project (its tabs, a session, Compare). */
  get inProject(): boolean {
    return 'id' in this.route;
  }

  private remember() {
    if (!('id' in this.route)) return;
    this.projectId = this.route.id;
    try {
      localStorage.setItem(LAST, String(this.route.id));
    } catch { /* storage blocked */ }
  }

  /** Forget the project opened last (it was deleted, or doesn't exist). */
  forget(id: number) {
    if (this.projectId !== id) return;
    this.projectId = null;
    try {
      localStorage.removeItem(LAST);
    } catch { /* storage blocked */ }
  }
}

export const router = new Router();

/** A project's tab: #/p/<id>/<tab>, with ?rev= when a revision other than the current one is picked. */
export function tabHref(pid: number, tab: Tab, rev?: number | null): string {
  return `#/p/${pid}/${tab}${rev != null ? `?rev=${rev}` : ''}`;
}

/** A revision's guided setup: #/p/<id>/setup?rev=<rid> (no rev: the current one); step: open that step. */
export function setupHref(pid: number, rev?: number | null, step?: string): string {
  const q = new URLSearchParams();
  if (rev != null) q.set('rev', String(rev));
  if (step) q.set('step', step);
  const qs = q.toString();
  return `#/p/${pid}/setup${qs ? `?${qs}` : ''}`;
}

/** A session, inside its project. A session without one (recorded before projects) opens inside the project open now. */
export function sessionHref(s: { id: number; project_id?: number | null }): string {
  const pid = s.project_id ?? router.projectId;
  return pid != null ? `#/p/${pid}/sessions/${s.id}` : '#/';
}

/** A session with one of its findings picked. */
export const findingHref = (s: { id: number; project_id?: number | null }, f: { key: string }): string => `${sessionHref(s)}?finding=${encodeURIComponent(f.key)}`;

/** Compare inside a project (the one open now unless given): #/p/<id>/compare?a=…&b=… */
export function compareHref(query: string, pid: number | null = router.projectId): string {
  return `#/p/${pid ?? 0}/compare${query ? `?${query.replace(/^\?/, '')}` : ''}`;
}
