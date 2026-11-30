// The phases and cycles in the live buffer (GET /api/live/cycles), asked for while a page shows them: Live's timeline
// strip and the Overview's bench row, on a bench (or in a recording) without current.
import { api, type LiveCycles } from './api';

const POLL_MS = 2000;

class LiveCyclesStore {
  now = $state.raw<LiveCycles | null>(null);
  private users = 0;
  private timer: ReturnType<typeof setInterval> | undefined;
  private busy = false;

  /** Poll until the returned cleanup. */
  use() {
    if (this.users++ === 0) {
      void this.poll();
      this.timer = setInterval(() => void this.poll(), POLL_MS);
    }
    return () => {
      if (--this.users === 0) clearInterval(this.timer);
    };
  }

  private async poll() {
    if (this.busy) return;
    this.busy = true;
    try {
      this.now = await api.liveCycles();
    } catch { /* the status poll says what's unreachable */ } finally {
      this.busy = false;
    }
  }
}

export const liveCycles = new LiveCyclesStore();
