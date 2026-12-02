// What the analyzer's check of its wires says now: polled while a page that warns about it is open (Live, the Record menu,
// the analyzer's guide), and "Swap in the settings".
import { api } from './api';
import { bus } from './bus.svelte';
import { chName, swapped, warnings, type I2cCheck, type WiringCheck } from './buswords';

const POLL_MS = 2000;
const NOTE_MS = 10000;

class Wires {
  check = $state.raw<WiringCheck | null>(null);
  found = $derived(warnings(this.check));
  busy = $state(false);
  error = $state('');
  /** Said for a moment after Swap. */
  note = $state('');
  /** "Not now": those channels aren't warned about on Live any more (until the page is loaded again). */
  private hidden = $state('');
  private users = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private noteTimer: ReturnType<typeof setTimeout> | undefined;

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

  async load() {
    const on = bus.analyzer && bus.analyzer.values?.enabled !== false;
    this.check = on ? await api.analyzerCheck().catch(() => null) : null;
  }

  private key = (i: I2cCheck) => `${i.sda}/${i.scl}`;
  isHidden(i: I2cCheck) {
    return this.hidden === this.key(i);
  }
  hide(i: I2cCheck) {
    this.hidden = this.key(i);
  }

  async swap(i: I2cCheck) {
    this.busy = true;
    this.error = '';
    try {
      const values = await api.setModuleSettings('analyzer', swapped(i));
      if (bus.analyzer) bus.analyzer.values = values;
      this.hidden = '';
      this.note = `Swapped: SDA is ${chName(i.scl)} and SCL ${chName(i.sda)} now. The next messages on the bus show if that's right.`;
      clearTimeout(this.noteTimer);
      this.noteTimer = setTimeout(() => (this.note = ''), NOTE_MS);
      await this.load();
    } catch (e) {
      this.error = (e as Error).message;
    } finally {
      this.busy = false;
    }
  }
}

export const wires = new Wires();
