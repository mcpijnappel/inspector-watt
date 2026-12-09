// The archive (GET /api/archive): one poll for Settings → Backups, the Sessions list and a recording's page. Every
// 1.5 s while it's busy or has a queue, else every 15 s, only while a page that shows it is open.

import { api, type ArchiveReport, type ArchiveSettingsIn } from './api';

const FAST_MS = 1500;
const SLOW_MS = 15000;

class Archive {
  now = $state<ArchiveReport | null>(null);
  error = $state('');
  private users = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  /** Called after a step finished (busy went back to null): pages reload what changed. */
  private done = new Set<() => void>();

  async load() {
    const was = this.now?.busy ?? null;
    try {
      this.now = await api.archive();
      this.error = '';
    } catch (e) {
      this.error = (e as Error).message;
    }
    if (was && (!this.now?.busy || this.now.busy.id !== was.id)) for (const f of this.done) f();
  }

  private get active(): boolean {
    return !!this.now && (!!this.now.busy || this.now.queue.length > 0);
  }

  private schedule() {
    if (this.timer) clearTimeout(this.timer);
    if (!this.users) return;
    this.timer = setTimeout(async () => {
      await this.load();
      this.schedule();
    }, this.active ? FAST_MS : SLOW_MS);
  }

  /** Poll while a component shows it: call in an $effect and return what it returns. `ondone`: a step finished. */
  watch(ondone?: () => void): () => void {
    this.users++;
    if (ondone) this.done.add(ondone);
    if (this.users === 1) void this.load().then(() => this.schedule());
    return () => {
      this.users--;
      if (ondone) this.done.delete(ondone);
      if (!this.users && this.timer) clearTimeout(this.timer);
    };
  }

  /** Something was asked: follow it closely. */
  async poke() {
    await this.load();
    this.schedule();
  }

  /** Is this recording waiting for, or in, an archive step? */
  pending(id: number): 'archive' | 'fetch' | 'step_down' | null {
    const n = this.now;
    if (!n) return null;
    if (n.busy?.id === id) return n.busy.op;
    return n.queue.find((q) => q.id === id)?.op ?? null;
  }

  async save(change: Partial<ArchiveSettingsIn>) {
    const cur = this.now?.settings;
    if (!cur) return;
    this.now = await api.saveArchiveSettings({ enabled: cur.enabled, below_gb: cur.below_gb, step_down: cur.step_down, ...change });
    this.schedule();
  }
}

export const archive = new Archive();
