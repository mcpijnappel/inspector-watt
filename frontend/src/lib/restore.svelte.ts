// Settings → Backups → Restore and import (GET /api/restore): one poll for the card. Every second while a restore or
// import runs, else every 15 s, only while the page is open.

import { api, type RestoreIn, type RestoreState, type ShareWhere } from './api';

const FAST_MS = 1000;
const SLOW_MS = 15000;

class Restore {
  now = $state<RestoreState | null>(null);
  error = $state('');
  private users = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;

  async load() {
    try {
      this.now = await api.restoreState();
      this.error = '';
    } catch (e) {
      this.error = (e as Error).message;
    }
  }

  private schedule() {
    if (this.timer) clearTimeout(this.timer);
    if (!this.users) return;
    this.timer = setTimeout(async () => {
      await this.load();
      this.schedule();
    }, this.now?.running ? FAST_MS : SLOW_MS);
  }

  /** Poll while a component shows it: call in an $effect and return what it returns. */
  watch(): () => void {
    this.users++;
    if (this.users === 1) void this.load().then(() => this.schedule());
    return () => {
      this.users--;
      if (!this.users && this.timer) clearTimeout(this.timer);
    };
  }

  private async after(p: Promise<RestoreState>) {
    const r = await p;
    this.now = { ...r, here: r.here ?? this.now?.here };
    this.schedule();
  }

  start = (body: RestoreIn) => this.after(api.restore(body));
  importItems = (folder: string, items: { where: ShareWhere; name: string }[]) => this.after(api.importFromShare(folder, items));
  stop = () => this.after(api.stopRestore());
  goOn = () => this.after(api.goOnRestore());
}

export const restoring = new Restore();
