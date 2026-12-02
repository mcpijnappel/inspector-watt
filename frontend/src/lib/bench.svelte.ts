// The board on the bench (a project's controller) and the bench menu's choices. Shared by the top bar, Live, Record,
// the Bus panel and the Projects pages.
import { api, type Bench, type BenchChoice } from './api';
import { powerWords } from './instruments';
import { live } from './live.svelte';

/** The voltage last switched on at, on the Live page (kept in the browser). */
export const VOLTS_KEY = 'pst.volts';
const DEFAULT_MV = 3700;

class BenchStore {
  now = $state<Bench | null>(null);
  choices = $state<BenchChoice[]>([]);
  loaded = $state(false);
  /** The controller on the bench, its revision and project (ids), for quick checks. */
  controllerId = $derived(this.now?.controller.id ?? null);
  revisionId = $derived(this.now?.revision.id ?? null);
  projectId = $derived(this.now?.project.id ?? null);
  /** The bench board's power: true/false, null while unknown. */
  powered = $derived(live.status?.power.on ?? null);
  /** What feeds it, in the chip: "on 3.70 V", "off", "?", or "on USB" when nothing here powers it. */
  powerText = $derived(powerWords(live.status?.power));
  /** The same on a phone's chip: "3.70 V", "USB". */
  powerShort = $derived(powerWords(live.status?.power, true));
  /** The board's power can be switched from here. */
  canSwitch = $derived(live.status?.power.can_switch ?? false);

  async load() {
    const [now, choices] = await Promise.all([api.bench(), api.benchChoices()]);
    this.now = now;
    this.choices = choices;
    this.loaded = true;
  }

  /** Load once (the top bar does this at start); errors are left to whoever shows them. */
  ensure() {
    if (!this.loaded) this.load().catch(() => {});
  }

  /** After a project, revision or controller changed: the menu's hints and the bench's limit may have too. */
  refresh() {
    this.load().catch(() => {});
  }

  /** The voltage Turn on uses when nothing was typed: the bench board's, else the one last switched on at, else 3.70 V. */
  onMv(): number {
    if (this.now) return this.now.controller.voltage_mv;
    try {
      const v = parseFloat((localStorage.getItem(VOLTS_KEY) ?? '').replace(',', '.'));
      if (Number.isFinite(v)) return Math.round(v * 1000);
    } catch { /* storage blocked */ }
    return DEFAULT_MV;
  }

  /** Power the board at `mv` (the Live page's Turn on, the bench menu's). The voltage is set first, so the board never
   *  powers up at a voltage this app didn't set; measuring starts if it was off. */
  async powerOn(mv: number) {
    const p = live.status?.power;
    const set = p?.voltage_from !== 'set' || p.voltage_mv !== mv || p.mode !== 'source';
    await api.power({ ...(set ? { voltage_mv: mv } : {}), on: true });
    if (live.status?.meter && !live.status.meter.streaming) await api.setStream(true);
  }

  async put(controllerId: number | null) {
    this.now = await api.setBench(controllerId);
    await this.load();
  }

  /** Put a controller on the bench (the bench menu, Live's "Put on the bench"). The board there is switched off first
   *  when `switchOff` (callers ask before: the next board may not take the same voltage). Nothing switches on. */
  async switchTo(controllerId: number, switchOff: boolean) {
    if (switchOff) await api.power({ on: false });
    await this.put(controllerId);
    await live.pollStatus();
  }
}

export const bench = new BenchStore();
