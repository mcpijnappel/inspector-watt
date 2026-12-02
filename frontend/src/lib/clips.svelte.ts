// The clip list for the board on the bench (GET /api/bench/wiring): loaded while something that shows it is open (the
// bench menu, the banner on Live, the analyzer guide's "Wire it"), and "Moved". The api remembers where each clip sat:
// a move goes away after Moved, or by itself once the bus decodes from the new place.
import { api, type BenchWiring } from './api';
import { bus } from './bus.svelte';

const POLL_MS = 5000;

class Clips {
  w = $state.raw<BenchWiring | null>(null);
  busy = $state(false);
  error = $state('');
  private users = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  /** In an $effect: polls while it's used. */
  use() {
    if (++this.users === 1) void this.poll();
    return () => {
      if (--this.users === 0) clearTimeout(this.timer);
    };
  }

  private async poll() {
    clearTimeout(this.timer);
    await this.load();
    clearTimeout(this.timer);
    if (this.users) this.timer = setTimeout(() => void this.poll(), POLL_MS);
  }

  /** Now (after a board or a channel changed). */
  async load() {
    const on = !bus.modulesKnown || (bus.analyzer && bus.analyzer.values?.enabled !== false);
    this.w = on ? await api.benchWiring().catch(() => this.w) : null;
  }

  async moved() {
    this.busy = true;
    this.error = '';
    try {
      this.w = await api.clipsMoved();
    } catch (e) {
      this.error = (e as Error).message;
    } finally {
      this.busy = false;
    }
  }
}

export const clips = new Clips();
