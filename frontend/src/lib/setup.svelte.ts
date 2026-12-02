// Settings › Instruments: what GET /api/setup says, polled while one of its pages is open, and the changes to it.
import { api, type Setup, type SetupInstrument } from './api';
import { live } from './live.svelte';

const POLL_MS = 2000;

class SetupStore {
  data = $state.raw<Setup | null>(null);
  error = $state('');
  private open = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private changes = 0;

  /** In an $effect: polls while the page is open. */
  watch() {
    if (++this.open === 1) void this.poll();
    return () => {
      if (--this.open === 0) clearTimeout(this.timer);
    };
  }

  private async poll() {
    clearTimeout(this.timer);
    await this.load();
    if (this.open) this.timer = setTimeout(() => void this.poll(), POLL_MS);
  }

  /** What's there now ("Check again"). */
  async load() {
    const n = this.changes;
    try {
      const s = await api.setup();
      if (n === this.changes) this.data = s; // a change meanwhile: its answer is newer
      this.error = '';
    } catch (e) {
      this.error = (e as Error).message;
    }
  }

  /** A change, shown at once, here and in the bench chip. Throws what it was refused with. */
  async change(fn: () => Promise<Setup>): Promise<Setup> {
    const s = await fn();
    this.changes++;
    this.data = s;
    void live.pollStatus();
    return s;
  }

  byId(id: string): SetupInstrument | undefined {
    return this.data?.instruments.find((i) => i.id === id);
  }

  /** The next instrument on this bench whose guide isn't finished. */
  nextAfter(id: string): SetupInstrument | undefined {
    const list = this.data?.instruments ?? [];
    const at = list.findIndex((i) => i.id === id);
    return [...list.slice(at + 1), ...list.slice(0, Math.max(at, 0))].find((i) => i.on_bench && !i.finished);
  }
}

export const setup = new SetupStore();

export const GITHUB = 'https://github.com/mcpijnappel/inspector-watt/blob/main/host-setup/setup.sh';
export const guideHref = (id: string) => `#/settings/instruments/${id}`;
