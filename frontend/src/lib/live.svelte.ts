// Live data: device status (polled), current (WebSocket, min/max/mean bins) and serial log lines (per source; the
// main log is `lines`).
//
// x values are "stream seconds": the index on capture's timeline × 10 µs (it runs since capture started, with or
// without the PPK2's samples). Log lines carry the same index, so lines and current share one time axis.
//
// Following: new bins arrive over the WebSocket and the window scrolls.
// Paused: the view is frozen at a moment; window changes, zooming and selections fetch exact data for that
// moment from the capture service's RAM buffer (the last 5 minutes).

import { api, type BufferWindow, type InstrumentInfo, type LogLine, type RangeStats, type Status } from './api';
import { afterClear, afterLook, type PauseCause } from './pause';
import { nothingComesIn, showsStrip } from './signals';
import { loadSmooth, MARGIN_S, saveSmooth } from './smooth';

export const PERIOD = 1e-5;
const POINTS = 1500; // bins across the visible window
const MAX_LINES = 2000;
export const BUFFER_S = 300;

export type LiveLine = Omit<LogLine, 'gap'> & { x: number | null; gap?: { end: number; reason: string } };
export type Range = { a: number; b: number }; // stream seconds

type CurrentMsg = { type: 'current'; generation: number; start: number; bin_samples: number; min: (number | null)[]; max: (number | null)[]; mean: (number | null)[] };
type LinesMsg = { type: 'lines'; source: string; lines: LogLine[] };
type StatusMsg = { type: 'status'; flash?: Status['flash'] } & Pick<Status, 'instruments' | 'meter' | 'power' | 'sources' | 'main_log'>;
const NO_LINES: LiveLine[] = [];
const toLive = ({ gap, ...l }: LogLine): LiveLine => ({ ...l, ...(gap ? { gap: { end: gap.end_idx * PERIOD, reason: gap.reason } } : {}), x: l.sample_idx == null ? null : l.sample_idx * PERIOD });

const idx = (s: number) => Math.round(s / PERIOD);

class LiveStore {
  status = $state<Status | null>(null);
  statusError = $state<string | null>(null);
  /** Every instrument, the modules' too (the bench chip and its menu); null until first known. */
  instruments = $state.raw<InstrumentInfo[] | null>(null);
  /** Live is the timeline strip instead of the chart: there's no current to draw (lib/signals.ts). */
  strip = $derived(showsStrip(this.status));
  /** This bench has no current meter: nothing measures, and that isn't an error (false while unknown). */
  noMeter = $derived(this.status != null && this.status.meter == null);
  wsOpen = $state(false);
  windowS = $state(loadWindow());
  /** Smooth scrolling while following (lib/smooth.ts); kept in the browser. */
  smooth = $state(loadSmooth());
  /** What the smooth chart shows right now (it trails the newest data): a pause freezes exactly this. */
  shown: Range | null = null;
  /** Bumped whenever the chart arrays change (they are plain arrays for speed). */
  version = $state(0);
  /** Recent lines of every serial source, by id (the main log's since the page opened; the others' since then too). */
  logs = $state.raw<Record<string, LiveLine[]>>({});

  paused = $state(false);
  /** Why it's paused (lib/pause.ts); null while following. */
  pausedBy = $state<PauseCause | null>(null);
  /** Nothing comes in: the board or measuring is off. */
  idle = $derived(nothingComesIn(this.status));
  /** The range shown while paused (stream seconds). */
  view = $state<Range | null>(null);
  zoomDepth = $state(0);
  selection = $state<Range | null>(null);
  selStats = $state<RangeStats | null>(null);
  loading = $state(false);
  message = $state('');

  /** The magnifier is on the chart: it keeps showing this, while new data goes on coming in behind it. */
  held = $state.raw<{ x: number[]; mn: (number | null)[]; mx: (number | null)[]; avg: (number | null)[]; version: number } | null>(null);

  x: number[] = [];
  mn: (number | null)[] = [];
  mx: (number | null)[] = [];
  avg: (number | null)[] = [];

  private ws: WebSocket | null = null;
  private epoch = 0;
  private gen = -1;
  private seqs: Record<string, number> = {};
  /** Sources whose recent lines were fetched (the main log's come with every connect). */
  private filled = new Set<string>();
  private retry = 0;
  private zoomStack: Range[] = [];
  private selToken = 0;
  private statusTimer: ReturnType<typeof setInterval> | undefined;
  private reconnectTimer: ReturnType<typeof setTimeout> | undefined;
  private started = false;
  /** Back to live, but the arrays still have the paused view: nothing for the magnifier to hold. */
  private stale = false;

  /** The main log's recent lines. */
  get lines(): LiveLine[] {
    const main = this.status?.main_log;
    return (main && this.logs[main]) || NO_LINES;
  }

  start() {
    if (this.started) return;
    this.started = true;
    void this.pollStatus();
    this.statusTimer = setInterval(() => void this.pollStatus(), 1000);
    void this.connect();
  }

  stop() {
    clearInterval(this.statusTimer);
    clearTimeout(this.reconnectTimer);
    this.epoch++;
    this.ws?.close();
    this.started = false;
  }

  async pollStatus() {
    void this.pollInstruments();
    try {
      this.status = await api.status(true);
      this.statusError = null;
    } catch (e) {
      this.statusError = (e as Error).message;
    }
  }

  private polling = false;
  private async pollInstruments() {
    if (this.polling) return; // a module that doesn't answer can take a few seconds
    this.polling = true;
    try {
      this.instruments = await api.instruments();
    } catch { /* the status poll says what's unreachable */ } finally {
      this.polling = false;
    }
  }

  /** Unix time of a stream time, from the newest status (null if unknown). */
  wallOf(s: number): number | null {
    const b = this.status?.buffer;
    if (!b || b.end_wall == null) return null;
    return b.end_wall - (b.end_idx * PERIOD - s);
  }

  /** Oldest stream time still in the RAM buffer. */
  get bufferStart(): number {
    return (this.status?.buffer.start_idx ?? 0) * PERIOD;
  }

  // window, pause, zoom -------------------------------------------------------------------------------------
  setWindow(seconds: number) {
    this.windowS = seconds;
    this.held = null;
    saveWindow(seconds);
    this.zoomStack = [];
    this.zoomDepth = 0;
    if (this.paused && this.view) void this.loadView({ a: this.view.b - seconds, b: this.view.b });
    else void this.connect();
  }

  setSmooth(on: boolean) {
    this.smooth = on;
    saveSmooth(on);
  }

  /** Keep the chart as it is while someone looks closely. Nothing else stops. */
  hold() {
    if (this.paused || this.held || this.stale || !this.x.length) return;
    // a version of its own: the chart takes these arrays, not the ones that go on
    this.held = { x: this.x.slice(), mn: this.mn.slice(), mx: this.mx.slice(), avg: this.avg.slice(), version: this.version + 0.5 };
  }

  release() {
    if (!this.held) return;
    this.held = null;
    this.version++;
  }

  pause(by: PauseCause = 'user') {
    if (this.paused) return;
    this.paused = true;
    this.pausedBy = by;
    if (this.held) {
      // what's on the screen, not what came in behind it
      ({ x: this.x, mn: this.mn, mx: this.mx, avg: this.avg } = this.held);
      this.release();
    }
    const s = this.shown;
    this.shown = null;
    if (s && this.x.length) {
      // the smooth chart trails the newest data: keep what it showed, not what came in after
      const i = indexAt(this.x, s.a - 1e-9) + 1;
      const j = indexAt(this.x, s.b) + 1;
      if (j > i) {
        this.x = this.x.slice(i, j);
        this.mn = this.mn.slice(i, j);
        this.mx = this.mx.slice(i, j);
        this.avg = this.avg.slice(i, j);
        this.version++;
      }
    }
    const n = this.x.length;
    this.view = n ? { a: this.x[0], b: this.x[n - 1] } : null;
  }

  resume() {
    this.paused = false;
    this.pausedBy = null;
    this.stale = true;
    this.view = null;
    this.zoomStack = [];
    this.zoomDepth = 0;
    this.clearSelection();
    void this.connect();
  }

  zoomTo(r: Range) {
    if (r.b - r.a < 20 * PERIOD) r = { a: (r.a + r.b) / 2 - 10 * PERIOD, b: (r.a + r.b) / 2 + 10 * PERIOD };
    this.pause();
    this.pausedBy = afterLook(this.pausedBy);
    if (this.view) this.zoomStack.push({ ...this.view });
    this.zoomDepth = this.zoomStack.length;
    this.clearSelection();
    void this.loadView(r);
  }

  zoomOut() {
    const prev = this.zoomStack.pop();
    this.zoomDepth = this.zoomStack.length;
    this.clearSelection();
    if (prev) void this.loadView(prev);
  }

  private async loadView(r: Range) {
    const a = Math.max(r.a, this.bufferStart);
    if (r.b <= a) {
      this.message = 'That part is no longer in the live buffer (it keeps the last 5 minutes).';
      return;
    }
    this.loading = true;
    try {
      const w = await api.window(idx(a), idx(r.b), POINTS);
      if (!this.paused) return; // back to live meanwhile
      this.view = { a, b: r.b };
      this.x = [];
      this.mn = [];
      this.mx = [];
      this.avg = [];
      this.appendWindow(w, false);
      this.message = a > r.a ? 'Part of this range is no longer in the live buffer.' : '';
    } catch (e) {
      this.message = (e as Error).message;
    } finally {
      this.loading = false;
    }
  }

  // selection ----------------------------------------------------------------------------------------------
  async select(r: Range) {
    this.pause('select');
    this.selection = r;
    this.selStats = null;
    const token = ++this.selToken; // $state wraps r in a proxy, so compare tokens, not objects
    try {
      const s = await api.rangeStats(idx(r.a), idx(r.b));
      if (token === this.selToken) this.selStats = s;
    } catch (e) {
      this.message = (e as Error).message;
    }
  }

  /** The selection's × and Escape: back to live too, when only the selection paused it. */
  dismissSelection() {
    const next = afterClear(this.pausedBy, this.idle);
    if (this.paused && !next) return this.resume();
    this.clearSelection();
    this.pausedBy = next;
  }

  clearSelection() {
    this.selToken++;
    this.selection = null;
    this.selStats = null;
  }

  // 1 cycle ------------------------------------------------------------------------------------------------
  /** Find the wake-to-wake period in the buffer and show exactly one cycle. */
  async showOneCycle(thresholdA: number) {
    this.message = '';
    const st = this.status ?? (await api.status());
    const end = st.buffer.end_idx;
    const start = Math.max(st.buffer.start_idx, end - BUFFER_S / PERIOD);
    const w = await api.window(start, end, 3000);
    const mean = w.mean ?? w.current ?? [];
    const k = w.bin_samples;
    const starts: number[] = [];
    let below = true;
    for (let i = 0; i < mean.length; i++) {
      const v = mean[i];
      if (v == null) continue;
      if (below && v > thresholdA) {
        const t = (w.start + i * k) * PERIOD;
        if (!starts.length || t - starts[starts.length - 1] > 1) starts.push(t);
        below = false;
      } else if (v <= thresholdA) below = true;
    }
    if (starts.length < 2) {
      this.message = `No repeating wake above ${thresholdA * 1e3} mA in the last ${BUFFER_S / 60} minutes.`;
      return;
    }
    const period = starts[starts.length - 1] - starts[starts.length - 2];
    this.fitCycle(starts[starts.length - 2], period);
    this.message = `One cycle: ${period.toFixed(1)} s from wake to wake.`;
  }

  /** Show exactly one cycle: the last complete one while paused, else a window as long as one. */
  fitCycle(start: number, period: number) {
    // starting just before its wake
    const a = start - Math.min(1, period * 0.02);
    if (this.paused) {
      this.pausedBy = afterLook(this.pausedBy);
      void this.loadView({ a, b: a + period });
    } else {
      this.windowS = Math.ceil(period * 1.02);
      this.held = null;
      saveWindow(this.windowS);
      void this.connect();
    }
  }

  // streaming ---------------------------------------------------------------------------------------------
  refresh() {
    void this.connect();
  }

  private binSamples() {
    return Math.max(1, Math.round(this.windowS / PERIOD / POINTS));
  }

  private clear() {
    this.stale = false;
    this.x = [];
    this.mn = [];
    this.mx = [];
    this.avg = [];
    this.version++;
  }

  private async connect() {
    const epoch = ++this.epoch;
    clearTimeout(this.reconnectTimer);
    this.ws?.close();
    this.ws = null;
    this.wsOpen = false;
    try {
      await this.backfill(epoch);
    } catch {
      /* api not reachable yet: the WebSocket retry below keeps trying */
    }
    if (epoch !== this.epoch) return;
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(`${proto}://${location.host}/ws/live?bin_us=${this.binSamples() * 10}`);
    this.ws = ws;
    ws.onopen = () => {
      if (epoch !== this.epoch) return;
      this.wsOpen = true;
      this.retry = 0;
      void this.catchUpMain(epoch);
    };
    ws.onmessage = (ev) => {
      if (epoch === this.epoch) this.onMessage(JSON.parse(ev.data));
    };
    ws.onclose = () => {
      if (epoch !== this.epoch) return;
      this.wsOpen = false;
      const delay = Math.min(5000, 500 * 2 ** this.retry++);
      this.reconnectTimer = setTimeout(() => void this.connect(), delay);
    };
  }

  private async backfill(epoch: number) {
    const st = await api.status();
    if (epoch !== this.epoch) return;
    this.status = st;
    if (!this.paused) this.clear();
    this.gen = st.buffer.generation;
    const end = st.buffer.end_idx;
    const span = this.windowS + this.margin();
    const start = Math.max(st.buffer.start_idx, end - Math.round(span / PERIOD));
    // Paused before anything was loaded (opened while the board is off): show the last data, frozen.
    const frozenEmpty = this.paused && !this.x.length;
    if ((!this.paused || frozenEmpty) && end - start > 100) {
      const w = await api.window(start, end, Math.round((POINTS * span) / this.windowS));
      if (epoch !== this.epoch || (this.paused && !frozenEmpty)) return;
      this.appendWindow(w, true);
      if (this.paused && this.x.length) this.view = { a: this.x[0], b: this.x[this.x.length - 1] };
    }
    const main = st.main_log;
    const total = (main && st.sources[main]?.lines) || 0;
    const lines = main && total ? await api.sourceLines(main, Math.max(-1, total - 1 - 400), 400) : [];
    if (epoch !== this.epoch) return;
    this.seqs = {};
    this.logs = {};
    this.filled = new Set(main ? [main] : []);
    if (main) this.addLines(main, lines);
  }

  /** A log tab of another source is shown: its recent lines, once (new ones come over the WebSocket). */
  async fill(source: string) {
    if (this.filled.has(source)) return;
    this.filled.add(source);
    const epoch = this.epoch;
    const total = this.status?.sources[source]?.lines ?? 0;
    if (!total) return;
    const lines = await api.sourceLines(source, Math.max(-1, total - 1 - 400), 400).catch(() => []);
    if (epoch !== this.epoch || !lines.length) return;
    // the WebSocket may have brought newer lines meanwhile: these go in front of them
    const have = this.logs[source] ?? NO_LINES;
    const first = have[0]?.seq ?? Infinity;
    const older = lines.filter((l) => l.seq < first).map(toLive);
    if (!have.length) return this.addLines(source, lines);
    const all = older.concat(have);
    this.logs = { ...this.logs, [source]: all.length > MAX_LINES ? all.slice(all.length - MAX_LINES) : all };
  }

  private async catchUpMain(epoch: number) {
    const main = this.status?.main_log;
    if (!main) return;
    const lines = await api.sourceLines(main, this.seqs[main] ?? -1, 1000).catch(() => []);
    if (epoch === this.epoch) this.addLines(main, lines);
  }

  private appendWindow(w: BufferWindow, trim: boolean) {
    const k = w.bin_samples;
    const mean = w.current ?? w.mean ?? [];
    const lo = w.current ?? w.min ?? [];
    const hi = w.current ?? w.max ?? [];
    for (let i = 0; i < mean.length; i++) {
      this.x.push((w.start + i * k) * PERIOD);
      this.avg.push(mean[i]);
      this.mn.push(lo[i]);
      this.mx.push(hi[i]);
    }
    if (trim) this.trim();
    this.version++;
  }

  private onMessage(m: CurrentMsg | LinesMsg | StatusMsg) {
    if (m.type === 'current') {
      if (this.paused) return; // the frozen view doesn't move
      if (m.generation !== this.gen) {
        this.gen = m.generation;
        this.clear();
      }
      for (let i = 0; i < m.mean.length; i++) {
        this.x.push((m.start + i * m.bin_samples) * PERIOD);
        this.avg.push(m.mean[i]);
        this.mn.push(m.min[i]);
        this.mx.push(m.max[i]);
      }
      this.trim();
      this.version++;
    } else if (m.type === 'lines') {
      this.addLines(m.source, m.lines);
    } else if (m.type === 'status' && this.status) {
      const { type: _t, flash, ...now } = m;
      this.status = { ...this.status, ...now, flash: flash === undefined ? this.status.flash : flash };
    }
  }

  /** Data kept before the window: the smooth chart's left edge trails the newest data. */
  private margin() {
    return this.smooth ? MARGIN_S : 0;
  }

  private trim() {
    const n = this.x.length;
    if (!n) return;
    const cutoff = this.x[n - 1] - this.windowS - this.margin();
    let i = 0;
    while (i < n && this.x[i] < cutoff) i++;
    if (i > 0) {
      this.x.splice(0, i);
      this.mn.splice(0, i);
      this.mx.splice(0, i);
      this.avg.splice(0, i);
    }
  }

  private addLines(source: string, lines: LogLine[]) {
    const seen = this.seqs[source] ?? -1;
    const fresh = lines.filter((l) => l.seq > seen);
    if (!fresh.length) return;
    this.seqs[source] = fresh[fresh.length - 1].seq;
    const add = fresh.map(toLive);
    const all = (this.logs[source] ?? NO_LINES).concat(add);
    this.logs = { ...this.logs, [source]: all.length > MAX_LINES ? all.slice(all.length - MAX_LINES) : all };
  }
}

function loadWindow(): number {
  try {
    const v = Number(localStorage.getItem('liveWindow'));
    if (v > 0 && v <= BUFFER_S) return v;
  } catch {
    /* storage blocked */
  }
  return 60;
}

function saveWindow(v: number) {
  try {
    localStorage.setItem('liveWindow', String(v));
  } catch {
    /* storage blocked */
  }
}

export const live = new LiveStore();

/** Mean of the non-null values in a[from..]. */
export function meanFrom(a: (number | null)[], from: number): number | null {
  let s = 0;
  let n = 0;
  for (let i = Math.max(0, from); i < a.length; i++) {
    const v = a[i];
    if (v != null) {
      s += v;
      n++;
    }
  }
  return n ? s / n : null;
}

/** Index of the last x <= t (binary search), or -1. */
export function indexAt(x: number[], t: number): number {
  let lo = 0;
  let hi = x.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (x[mid] <= t) {
      ans = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return ans;
}
