// The computer the tracker runs on (GET /api/health/computer): its readings and the warnings a person has to act on
// (power, heat, a slowed CPU, disk). Polled every 5 s while the app is open: the top bar shows the warnings on every page.

import { api, type Computer } from './api';

const POLL_MS = 5000;

class ComputerState {
  now = $state<Computer | null>(null);
  error = $state('');
  private started = false;

  ensure() {
    if (this.started) return;
    this.started = true;
    void this.poll();
    setInterval(() => void this.poll(), POLL_MS);
  }

  async poll() {
    try {
      this.now = await api.computer();
      this.error = '';
    } catch (e) {
      this.error = (e as Error).message;
    }
  }

  get warnings() {
    return this.now?.warnings ?? [];
  }
}

export const computer = new ComputerState();
