// Restart and shut down the computer the tracker runs on (api hostpower.py). One confirmation for both ways in
// (Settings → Health → This computer, the top bar's ⋯ menu), and the full screen after the request: shutting down
// waits until the api stops answering; restarting reloads the page once the computer is back (a new boot time, or
// the api answering again after it was gone).

import { api } from './api';
import type { PowerAction } from './powerwords';

const POLL_MS = 2000;

export type After = { action: PowerAction; name: string; pi: boolean; booted: number | null };

class HostPower {
  /** The confirmation that is open. */
  asking = $state<PowerAction | null>(null);
  /** After the request: the full screen. */
  after = $state<After | null>(null);
  /** The api no longer answers. */
  gone = $state(false);
  /** Seconds since the request. */
  elapsed = $state(0);
  private timers: ReturnType<typeof setInterval>[] = [];

  open(action: PowerAction) {
    this.asking = action;
  }

  close() {
    this.asking = null;
  }

  /** Ask the api; throws its refusal (the dialog shows it). */
  async ask(action: PowerAction, stopRecording: boolean, name: string, pi: boolean) {
    let booted: number | null = null;
    try {
      booted = (await api.computer()).booted_at;
    } catch {
      /* a restart is then seen by the api coming back */
    }
    await api.askComputerPower(action, stopRecording);
    this.asking = null;
    this.after = { action, name, pi, booted };
    this.watch();
  }

  private watch() {
    const t0 = Date.now();
    this.timers.forEach(clearInterval);
    this.timers = [
      setInterval(() => (this.elapsed = (Date.now() - t0) / 1000), 1000),
      setInterval(() => void this.poll(), POLL_MS),
    ];
  }

  private async poll() {
    const a = this.after;
    if (!a) return;
    try {
      const r = await fetch('/api/health/computer', { cache: 'no-store', signal: AbortSignal.timeout(POLL_MS) });
      if (!r.ok) throw new Error(String(r.status));
      const c = (await r.json()) as { booted_at: number | null };
      const restarted = a.booted != null && c.booted_at != null && c.booted_at !== a.booted;
      if (this.gone || restarted) location.reload();
    } catch {
      this.gone = true;
    }
  }
}

export const hostPower = new HostPower();
