// Settings → Backups, backing up (GET /api/backups): one poll for the status card on top and the Backup and Last runs
// cards below the share. Every 2 s while a backup runs or waits, else every 10 s, only while the page is open.

import { api, type BackupReport, type BackupSettingsIn } from './api';

const FAST_MS = 2000;
const SLOW_MS = 10000;

class Backups {
  now = $state<BackupReport | null>(null);
  error = $state('');
  private users = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;

  async load() {
    try {
      this.now = await api.backups();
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
    }, this.now && this.now.phase !== 'idle' ? FAST_MS : SLOW_MS);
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

  /** Back up now; the poll speeds up to follow it. */
  async runNow() {
    await api.backUpNow();
    await this.load();
    this.schedule();
  }

  /** Save a change to the switch or its ticks at once (in this browser's time zone, for the schedule). */
  async save(change: Partial<BackupSettingsIn>) {
    const cur = this.now?.settings;
    if (!cur) return;
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
    const body: BackupSettingsIn = {
      enabled: cur.enabled, after_recording: cur.after_recording, before_update: cur.before_update,
      bin_days: cur.bin_days, overdue_days: cur.overdue_days, ...change,
      schedule: { ...cur.schedule, ...(change.schedule ?? {}), tz },
    };
    this.now = await api.saveBackupSettings(body);
    this.schedule();
  }
}

export const backups = new Backups();
