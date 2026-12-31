// Every session (summaries), shared by the Sessions page and the list next to a session. Loaded again every 5 s on the
// Sessions page or while something records (a running session grows), else every 30 s; and at once after a change.
import { api, type SessionSummary } from './api';
import { live } from './live.svelte';

const FAST_MS = 5000;
const SLOW_MS = 30000;

class SessionList {
  all = $state.raw<SessionSummary[]>([]);
  loaded = $state(false);
  error = $state('');
  private at = 0;
  private users = 0;
  private quick = 0;
  private timer: ReturnType<typeof setInterval> | undefined;

  load = async () => {
    this.at = Date.now();
    try {
      this.all = await api.sessions();
      this.error = '';
    } catch (e) {
      this.error = (e as Error).message;
    } finally {
      this.loaded = true;
    }
  };

  /** Keep it up to date while a component shows it: `$effect(() => sessionList.use())`. */
  use(fast = false) {
    this.users++;
    if (fast) this.quick++;
    void this.load();
    this.timer ??= setInterval(() => {
      const wait = this.quick || live.status?.session?.active ? FAST_MS : SLOW_MS;
      if (Date.now() - this.at >= wait - 500) void this.load();
    }, FAST_MS);
    return () => {
      this.users--;
      if (fast) this.quick--;
      if (this.users) return;
      clearInterval(this.timer);
      this.timer = undefined;
    };
  }

  byId(id: number | null | undefined) {
    return this.all.find((s) => s.id === id);
  }
}

export const sessionList = new SessionList();
