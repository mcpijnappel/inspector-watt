<script lang="ts">
  import { untrack } from 'svelte';
  import { bench } from '../lib/bench.svelte';
  import { sessionHref, tabHref } from '../lib/router.svelte';
  import CurrentChart from '../components/CurrentChart.svelte';
  import LogAxis, { type AxisLog } from '../components/LogAxis.svelte';
  import LogPanel from '../components/LogPanel.svelte';
  import LogViewSwitch from '../components/LogViewSwitch.svelte';
  import MagnifierButton from '../components/MagnifierButton.svelte';
  import UsbConsole from '../components/UsbConsole.svelte';
  import BusPanel from '../components/BusPanel.svelte';
  import ChipLanes from '../components/ChipLanes.svelte';
  import { lanesFor, lanesPref, setLanesPref, type ChartScale } from '../lib/lanes';
  import { library } from '../lib/chips.svelte';
  import { batteryHours, batteryText } from '../lib/battery';
  import { bus } from '../lib/bus.svelte';
  import ClipMoves from '../components/ClipMoves.svelte';
  import WireWarnings from '../components/WireWarnings.svelte';
  import TimelineStrip from '../components/TimelineStrip.svelte';
  import ControlStrip from '../components/ControlStrip.svelte';
  import { api, type ResetGroup, type Rule } from '../lib/api';
  import { fmtAmps, fmtClock, fmtDuration, fmtLife, fmtSpanMs, plural } from '../lib/format';
  import { liveCycles } from '../lib/livecycles.svelte';
  import { otherColor } from '../lib/palette';
  import { hasCurrent, lateMeter, recordsNoCurrent } from '../lib/signals';
  import { gapSpans } from '../lib/loggaps';
  import { sameLine, startsPhase, toneOf, type Line } from '../lib/logrows';
  import { logview } from '../lib/logview.svelte';
  import { sinceText } from '../lib/lost';
  import { afterClear, escapesSelection, OVERLAYS } from '../lib/pause';
  import { indexAt, live, meanFrom, PERIOD, type LiveLine } from '../lib/live.svelte';
  import { frame } from '../lib/frame.svelte';
  import { decimals, fromWindow, type Loader } from '../lib/lens';
  import { magnifier } from '../lib/magnifier.svelte';
  import { usb } from '../lib/usb.svelte';
  import type { ChartBand, ChartCursor, ChartMark, StripRow } from '../lib/types';

  const WINDOWS: [number, string][] = [[10, '10 s'], [30, '30 s'], [60, '1 min'], [120, '2 min'], [300, '5 min']];

  let log = $state(true);
  let showBand = $state(true);
  let showAvg = $state(true);
  let selected = $state<LiveLine | null>(null);
  let actionError = $state('');
  let wakeThresholdA = $state(5e-3);

  $effect(() => {
    api.lastConfig().then((l) => { if (l?.config.wake_threshold_ua) wakeThresholdA = l.config.wake_threshold_ua * 1e-6; }).catch(() => {});
  });

  const st = $derived(live.status);
  const m = $derived(st?.meter);
  /** No current to draw: the timeline strip (phases, log lines, buses), and the log gets the room. */
  const strip = $derived(live.strip);
  /** A PPK2 that was plugged in while a recording without current runs. */
  const late = $derived(lateMeter(st));
  const session = $derived(st?.session?.active ? st.session.session : undefined);
  const presetWindow = $derived(WINDOWS.some(([s]) => s === live.windowS));
  /** The chart scrolls by the clock (lib/smooth.ts): switched on, and following (not paused or zoomed). */
  const smoothing = $derived(live.smooth && !live.paused);
  function chartScale(sc: ChartScale) {
    scale = sc;
    // a pause freezes what the smooth chart shows, not the newest data it hasn't scrolled to yet
    live.shown = smoothing ? { a: sc.min, b: sc.max } : null;
  }

  // The magnifier: the chart holds still while the glass is on it, and goes on from now when it leaves. What it shows
  // meanwhile is live.held; the numbers above it and the log go on.
  let glass = $state(false);
  $effect(() => {
    if (!glass) return untrack(() => live.release());
    if (!live.held && !live.paused) {
      void live.version; // nothing to hold yet (it reconnects): with the first data
      untrack(() => live.hold());
    }
  });
  $effect(() => () => live.release());
  const chart = $derived.by(() => {
    if (live.held) return live.held;
    const version = live.version;
    return { x: live.x, mn: live.mn, mx: live.mx, avg: live.avg, version };
  });
  const loadLens: Loader = (a, b, points, signal) =>
    api.window(Math.floor(a / PERIOD), Math.ceil(b / PERIOD), points, signal).then((w) => fromWindow(w, PERIOD));
  /** Clock time, as fine as the chart can tell apart. */
  function lensClock(t: number, scale: number): string {
    const d = Math.min(3, decimals(scale));
    const text = clock(t);
    return live.wallOf(t) == null ? text : text.slice(0, d ? 9 + d : 8);
  }

  // Unexpected board resets in the recording, from the api (re-read every 15 s while recording).
  let resets = $state<{ count: number; groups: ResetGroup[] } | null>(null);
  const sessionId = $derived(session?.id ?? null);
  $effect(() => {
    const id = sessionId;
    resets = null;
    if (id == null) return;
    const load = () => api.session(id).then((d) => { if (sessionId === id) resets = d.resets; }).catch(() => {});
    void load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  });

  const stats = $derived.by(() => {
    void live.version;
    const x = live.x;
    const n = x.length;
    if (!n) return null;
    const last = x[n - 1];
    // the window (smooth scrolling keeps a little more data than it shows)
    const from = indexAt(x, last - live.windowS - 1e-9) + 1;
    let peak: number | null = null;
    for (let i = from; i < n; i++) { const v = live.mx[i]; if (v != null && (peak == null || v > peak)) peak = v; }
    return { now: meanFrom(live.avg, indexAt(x, last - 0.5) + 1), win: meanFrom(live.avg, from), peak };
  });
  const sessionAvg = $derived(session?.charge_c != null && session.measured_s > 0 ? session.charge_c / session.measured_s : null);
  const lifeAvg = $derived(sessionAvg ?? stats?.win ?? null);

  /** The bus row under the mouse (Bus panel), shaded on the chart. */
  const busLit = $derived(bus.hover ? { a: bus.hover.a * PERIOD, b: bus.hover.b * PERIOD, label: bus.hover.label } : null);
  // chip lanes under the chart: the decoded messages in the window, a tick each
  let showLanes = $state(lanesPref());
  let scale = $state<ChartScale | null>(null);
  let laneHover = $state<{ a: number; b: number; label: string } | null>(null);
  $effect(() => { if (bus.events.length) library.ensure(); });
  $effect(() => (showLanes && bus.analyzer ? bus.use() : undefined)); // keep the messages coming with the panel folded
  // chips with a message in the window (to the second: the window moves with every frame)
  const laneFrom = $derived(Math.floor(scale?.min ?? 0));
  const lanes = $derived(showLanes && bus.analyzer ? lanesFor(bus.events.filter((e) => (e.end_idx ?? e.start_idx) * PERIOD >= laneFrom), bus.chips, (i) => i * PERIOD) : []);
  const busHighlight = $derived([busLit, laneHover].filter((h) => h != null));

  /** The last firmware flash, while it's in the live buffer: shaded on the chart. */
  const flashHighlights = $derived.by(() => {
    const f = live.status?.flash;
    const end = live.status?.buffer.end_idx;
    if (!f || f.start_idx == null || end == null || f.status === 'cancelled') return [];
    const running = f.end_idx == null;
    return [{ a: f.start_idx * PERIOD, b: (f.end_idx ?? end) * PERIOD, label: running ? 'flashing…' : `flash ${f.meta.version ?? ''}`.trim() }];
  });
  const gaps = $derived(gapSpans(live.lines));
  /** The main log's lines under the chart. */
  const inView = $derived.by(() => {
    const x0 = chart.x[0] ?? Infinity;
    const x1 = chart.x[chart.x.length - 1] ?? -Infinity;
    return live.lines.filter((l) => !l.gap && l.x != null && l.x >= x0 && l.x <= x1);
  });
  let rowMarks = $state.raw<ChartMark[]>([]);
  const markers = $derived<ChartMark[]>(logview.shown === 'rows' ? rowMarks : inView.map((l) => ({ x: l.x!, tone: toneOf(l) })));

  // the timeline strip: phases and cycles from the log (the api reads it with the project's rules)
  $effect(() => (strip ? liveCycles.use() : undefined));
  const lc = $derived(strip ? liveCycles.now : null);
  const stripView = $derived.by(() => {
    void live.version;
    const n = live.x.length;
    return n ? { a: live.x[0], b: Math.max(live.x[n - 1], live.x[0] + 0.1) } : { a: -live.windowS, b: 0 };
  });
  const stripRows = $derived.by<StripRow[]>(() => {
    const v = stripView;
    const spans: ChartBand[] = [];
    for (const c of lc?.cycles ?? []) {
      c.phases.forEach(([rule, a, end], i) => {
        // the phase that goes on runs to the newest moment, also between two looks
        const b = !c.closed && i === c.phases.length - 1 ? Math.max(end, v.b) : end;
        if (b > v.a && a < v.b) spans.push({ a, b, color: lc!.rules[rule]?.color ?? otherColor(), label: lc!.rules[rule]?.name });
      });
    }
    const ticksOf = (lines: LiveLine[]) => lines.filter((l) => !l.gap && l.x != null && l.x >= v.a && l.x <= v.b).map((l) => l.x as number);
    return [...(lc?.rules.length ? [{ label: 'phases', spans }] : []), ...(lc?.rules.length && logview.shown === 'rows' ? [] : [{ label: 'log', ticks: inView.map((l) => l.x!), gaps, tick: '--muted' },
      ...otherLogs.filter((s) => s.use === 'extra').map((s) => ({ label: s.label, tick: '--muted', ticks: ticksOf(live.logs[s.id] ?? []), gaps: gapSpans(live.logs[s.id] ?? []) }))])];
  });
  const cyclesInView = $derived(lc?.profile ? lc.cycles.filter((c) => c.end_t > stripView.a && c.t < stripView.b).length : null);
  const linesIn = (a: number, b: number) => live.lines.filter((l) => l.x != null && l.x >= a && l.x < b).length;
  const lastClosed = $derived(lc?.cycles.filter((c) => c.closed).at(-1));
  function oneLogCycle() {
    if (lastClosed) live.fitCycle(lastClosed.t, lastClosed.end_t - lastClosed.t);
  }
  const hasBusEvents = $derived(bus.analyzer && bus.events.length > 0);

  const cursor = $derived.by<ChartCursor>(() => {
    if (!selected || selected.x == null) return null;
    const i = indexAt(chart.x, selected.x);
    return { x: selected.x, title: strip ? fmtClock(selected.wall) : `${fmtClock(selected.wall)} · ${fmtAmps(i >= 0 ? chart.avg[i] : null)}`, text: selected.text };
  });

  const clock = (s: number) => {
    const w = live.wallOf(s);
    return w == null ? `${s.toFixed(3)} s` : fmtClock(w);
  };
  const clearLabel = $derived(afterClear(live.pausedBy, live.idle) ? 'Clear selection' : 'Clear selection, back to live');
  const viewText = $derived(live.view ? `${clock(live.view.a)} – ${clock(live.view.b)} (${fmtSpanLocal(live.view.b - live.view.a)})` : '');

  function fmtSpanLocal(s: number): string {
    if (s < 0.001) return `${(s * 1e6).toFixed(0)} µs`;
    if (s < 1) return `${(s * 1e3).toFixed(s < 0.01 ? 2 : 1)} ms`;
    return `${s.toFixed(s < 10 ? 3 : 1)} s`;
  }

  async function startMeasuring() {
    actionError = '';
    try {
      await api.setStream(true);
      await live.pollStatus();
      live.refresh();
    } catch (e) {
      actionError = (e as Error).message;
    }
  }

  /** Count lost samples from now on; measuring and a recording go on. */
  let resetting = $state(false);
  let lostEl = $state<HTMLElement>();
  async function resetLost() {
    actionError = '';
    resetting = true;
    try {
      const meter = await api.resetLost();
      if (live.status) live.status = { ...live.status, meter };
      lostEl?.focus({ preventScroll: true }); // the button goes away
    } catch (e) {
      actionError = (e as Error).message;
    } finally {
      resetting = false;
    }
  }

  function onEscape(e: KeyboardEvent) {
    if (live.selection && escapesSelection(e, e.target as HTMLElement | null, document.querySelector(OVERLAYS) != null)) live.dismissSelection();
  }

  async function oneCycle() {
    actionError = '';
    try {
      await live.showOneCycle(wakeThresholdA);
    } catch (e) {
      actionError = (e as Error).message;
    }
  }

  // The log tabs: the main log (the UART adapter's by default), then every other source that's an extra log or has
  // lines (an off one is live only), then the board's USB console. The project's Hardware › Logs & buses sets the uses.
  const USE_WORDS = { main: 'main log', extra: 'extra log, stored', bus: 'bus', off: 'off, not stored' } as const;
  const mainSrc = $derived(st?.main_log ? st.sources[st.main_log] : undefined);
  const otherLogs = $derived(Object.values(st?.sources ?? {})
    .filter((s) => s.id !== st?.main_log && s.id !== 'usb' && (s.use === 'extra' || s.lines > 0))
    .sort((a, b) => Number(b.use === 'extra') - Number(a.use === 'extra') || a.label.localeCompare(b.label)));
  function statusOf(s: typeof mainSrc, n: number): string {
    if (!s) return `No main log · ${n} lines`;
    const m = s as typeof s & { connected?: boolean; baud?: number };
    const conn = m.connected == null ? '' : ` ${m.connected ? 'connected' : 'offline'}`;
    return `${m.label}${conn}${m.baud ? ` · ${m.baud} baud` : ''} · ${USE_WORDS[m.use]} · ${n} lines`;
  }
  // The tab actually shown: a saved tab falls back to the main log when its source isn't there (or is the main log).
  const shownTab = $derived(usb.tab === 'usb' && st?.sources.usb ? 'usb' : otherLogs.some((s) => s.id === usb.tab) ? usb.tab : 'main');
  const shownSrc = $derived(shownTab === 'main' || shownTab === 'usb' ? mainSrc : st?.sources[shownTab]);
  function pickLine(l: Line) {
    if (l.gap && l.x != null) void live.select({ a: l.x, b: l.gap.end });
    else selected = sameLine(selected, l) ? null : (l as LiveLine);
  }
  const shownLines = $derived(shownTab === 'main' || shownTab === 'usb' ? live.lines : live.logs[shownTab] ?? []);
  $effect(() => { if (shownTab !== 'main' && shownTab !== 'usb') void live.fill(shownTab); });
  // the rows under the chart: the main log, then every other one that's stored
  const axisLogs = $derived<AxisLog[]>([{ id: st?.main_log ?? 'main', label: `${mainSrc?.label ?? 'Log'} · main log`, main: true, lines: live.lines },
    ...otherLogs.filter((s) => s.use === 'extra').map((s) => ({ id: s.id, label: s.label, lines: live.logs[s.id] ?? NONE }))]);
  const NONE: LiveLine[] = [];
  $effect(() => { if (logview.shown === 'rows') for (const l of axisLogs.slice(1)) void live.fill(l.id); });
  // the lines that start a phase, from the rules of the board on the bench
  let rules = $state.raw<Rule[]>([]);
  $effect(() => {
    const id = bench.now?.settings?.profile_id;
    rules = [];
    if (id != null) api.profiles().then((all) => { if (bench.now?.settings?.profile_id === id) rules = all.find((p) => p.id === id)?.rules ?? []; }).catch(() => {});
  });
  const startsRule = $derived(startsPhase(rules));
  /** The moment under the magnifier. */
  let moment = $state<number | null>(null);
  const holding = $derived(frame.phone && moment != null);
  const usbWaits = $derived(!!(st?.sources.usb?.wanted && st.sources.usb.menu));
  const manyTabs = $derived(!!st?.sources.usb || otherLogs.length > 0);
  // The logic analyzer module: the Bus panel shows when it's installed and switched on.
  $effect(() => bus.watch());
  const busPanel = $derived(bus.analyzer != null && bus.analyzer.values?.enabled !== false);
</script>

<svelte:window onkeydowncapture={onEscape} />

<div class="page">
  {#if live.statusError}
    <div class="banner bad">Can't reach the API: {live.statusError}. Retrying…</div>
  {:else if late}
    <div class="banner warnb">{late.label} connected: stop and start again to record its current.</div>
  {:else if m && !m.connected}
    <div class="banner bad">{m.label} not connected{m.error ? ` (${m.error})` : ''}. Plug it in: it reconnects by itself.{recordsNoCurrent(st) ? ' This recording is without current.' : ''}</div>
  {:else if m && !m.streaming}
    <div class="banner">Measuring is off. <button class="btn small primary" type="button" onclick={startMeasuring}>Start measuring</button></div>
  {/if}
  {#if actionError}<div class="banner bad">{actionError}</div>{/if}
  {#if busPanel}<WireWarnings later /><ClipMoves />{/if}

  {#if !frame.shown.column}<ControlStrip />{/if}

  {#if strip}
  <section class="kpis" aria-label="Summary">
    <div class="kpi"><div class="label">Last cycle</div><div class="value">{lc?.last_cycle_s != null ? fmtSpanMs(lc.last_cycle_s) : '–'}</div><div class="sub">{lc?.profile && lc.rules.length ? (lc.last_cycle_s != null ? 'from its first log line to the next one’s' : 'no finished cycle in the last 5 min') : lc ? 'no phase rules yet' : ''}</div></div>
    <div class="kpi"><div class="label">Cycles in view</div><div class="value">{cyclesInView ?? '–'}</div><div class="sub">{live.paused ? 'on screen' : 'in the visible window'}</div></div>
    <div class="kpi">
      <div class="label">Session</div>
      <div class="value">{session ? fmtDuration(session.duration_s) : 'not recording'}</div>
      <div class="sub">{session ? (hasCurrent(session) ? session.kind : 'without current') : 'Record, or Save… afterwards'}</div>
      {@render resetLine()}
    </div>
    <div class="kpi"><div class="label">Log</div><div class="value">{lc ? `${lc.lines_per_min} lines/min` : '–'}</div><div class="sub">{mainSrc ? mainSrc.label : 'no main log'}</div></div>
  </section>
  {:else}<section class="kpis" aria-label="Summary">
    <div class="kpi"><div class="label">Now</div><div class="value">{fmtAmps(stats?.now)}</div><div class="sub">{live.paused ? 'at the end of the view' : 'average of the last 0.5 s'}</div></div>
    <div class="kpi"><div class="label">{live.paused ? 'On screen' : 'Visible window'}</div><div class="value">{fmtAmps(stats?.win)}</div><div class="sub">average · peak {fmtAmps(stats?.peak)}</div></div>
    <div class="kpi">
      <div class="label">Session</div>
      <div class="value">{session ? fmtDuration(session.duration_s) : 'not recording'}</div>
      <div class="sub">{session ? (hasCurrent(session) ? `${session.kind} · average ${fmtAmps(sessionAvg)}` : 'without current') : 'Record, or Save… afterwards'}</div>
      {@render resetLine()}
    </div>
    {#if session?.battery}
      {@const b = session.battery}
      <div class="kpi">
        <div class="label">Emulated battery</div>
        <div class="value">{b.soc != null ? `${b.soc.toFixed(1)} % · ` : ''}{(b.voltage_mv / 1000).toFixed(3)} V</div>
        <div class="sub">{b.below_cutoff ? `below the cutoff, going down to ${(b.floor_mv / 1000).toFixed(2)} V` : b.eta_s != null ? `cutoff (${(b.cutoff_mv / 1000).toFixed(2)} V) in ${b.eta_s < 3600 ? `≈ ${fmtDuration(b.eta_s)}` : fmtLife(b.eta_s / 3600)}` : 'cutoff soon'} · then {b.on_cutoff === 'hunt' ? 'brown-out hunt' : 'Board off'}</div>
      </div>
    {/if}
    <div class="kpi">
      <div class="label">Battery{bench.now?.battery ? ` (${bench.now.battery.capacity_mah} mAh)` : ''}</div>
      <div class="value">{fmtLife(batteryHours(bench.now?.battery, lifeAvg))}</div>
      <div class="sub">{#if bench.now && !bench.now.battery}<a href={tabHref(bench.now.project.id, 'hardware', bench.now.revision.id)}>Set a battery</a>{:else}<span title={bench.now?.battery ? batteryText(bench.now.battery) : undefined}>at the {session ? 'session' : 'window'} average</span>{/if}</div>
    </div>
    <div class="kpi">
      <div class="label">Data</div>
      <div class="lostrow">
        <div class="value" tabindex="-1" bind:this={lostEl}>{m ? `${m.stream.lost} lost` : '–'}</div>
        {#if m?.stream.lost}<button class="reset" type="button" aria-label="Reset the lost count" disabled={resetting}
          title="Count lost samples from now on. Measuring goes on, and a recording keeps its own gaps." onclick={resetLost}>Reset</button>{/if}
      </div>
      {#if sinceText(m?.stream)}<div class="sub" role="status">{sinceText(m?.stream)}</div>{/if}
      <div class="sub">{m?.stream.rate_sps ? `${(m.stream.rate_sps / 1000).toFixed(1)} kS/s` : 'no stream'}{m?.stream.clock_drift_ppm != null ? ` · clock ${m.stream.clock_drift_ppm.toFixed(1)} ppm` : ''}</div>
    </div>
  </section>{/if}

  {#if strip}
  <section class="panel chartpanel" aria-label="Timeline">
    <div class="panel-head">
      <h2>Timeline</h2>
      <div class="seg" role="group" aria-label="Time window">
        {#each WINDOWS as [s, label] (s)}
          <button type="button" aria-pressed={!live.paused && live.windowS === s} onclick={() => live.setWindow(s)}>{label}</button>
        {/each}
        <button type="button" aria-pressed={!live.paused && !presetWindow} disabled={!lastClosed} title="Show as much as the last cycle takes" onclick={oneLogCycle}>1 cycle</button>
      </div>
      <LogViewSwitch waiting={usbWaits} />
      <span class="spacer"></span>
      {#if live.zoomDepth > 0}
        <button class="btn small ghost" type="button" onclick={() => live.zoomOut()}>Zoom out</button>
      {/if}
    </div>
    {@render pausedBar()}
    {#if live.selection}
      {@const sel = live.selection}
      <div class="sel-bar" aria-live="polite">
        <span class="mono"><strong>Selection {fmtSpanMs(sel.b - sel.a)}</strong></span>
        <span class="mono">{plural(linesIn(sel.a, sel.b), 'log line')}</span>
        {#if lc?.rules.length}<span class="mono">{plural(lc.cycles.filter((c) => c.t >= sel.a && c.t < sel.b).length, 'cycle start')}</span>{/if}
        <span class="spacer"></span>
        {@render selButtons()}
      </div>
    {/if}
    {#if live.message}<div class="info">{live.message}</div>{/if}
    <div class="chartwrap">
      <TimelineStrip rows={stripRows} view={stripView} version={live.version} selection={live.selection} onselect={(r) => live.select(r)} {cursor}
        highlights={[...flashHighlights, ...busHighlight]} endLabel={live.paused ? 'end' : 'now'} label="Phases and log lines over time" onscale={(sc) => (scale = sc)} />
      {#if lanes.length}<ChipLanes {lanes} {scale} lit={busLit} onhover={(h) => (laneHover = h)} label="Chip lanes: bus messages in this window" />{/if}
      {@render logRows()}
    </div>
    <div class="legend">
      {#each lc?.rules ?? [] as r, i (i)}<span><i class="sw ph" style:background={r.color}></i>{r.name}</span>{/each}
      <span><i class="sw tick"></i>log line</span>
      {#if flashHighlights.length}<span><i class="sw flash"></i>firmware flash</span>{/if}
      {#if hasBusEvents}<label class="lanetog"><input type="checkbox" bind:checked={showLanes} onchange={() => setLanesPref(showLanes)} /> chip lanes</label>{/if}
      <span class="faint">Drag to select a range · click a log line to put the cursor there</span>
    </div>
  </section>
  {/if}

  <div class="body" class:nometer={strip}>
    {#if !strip || busPanel}<div class="maincol">
    {#if !strip}<section class="panel chartpanel" aria-label="Current">
      <div class="panel-head">
        <h2>Current</h2>
        <div class="seg" role="group" aria-label="Time window">
          {#each WINDOWS as [s, label] (s)}
            <button type="button" aria-pressed={!live.paused && live.windowS === s} onclick={() => live.setWindow(s)}>{label}</button>
          {/each}
          <button type="button" aria-pressed={!live.paused && !presetWindow} title="Find the time between the last two wakes (current above {wakeThresholdA * 1e3} mA) and show one cycle" onclick={oneCycle}>1 cycle</button>
        </div>
        <MagnifierButton />
        <div class="seg" role="group" aria-label="Scale">
          <button type="button" aria-pressed={log} onclick={() => (log = true)}>Log</button>
          <button type="button" aria-pressed={!log} onclick={() => (log = false)}>Lin</button>
        </div>
        <LogViewSwitch waiting={usbWaits} />
        <span class="spacer"></span>
        {#if live.zoomDepth > 0}
          <button class="btn small ghost" type="button" onclick={() => live.zoomOut()}>Zoom out</button>
        {/if}
      </div>

      {@render pausedBar()}
      {#if live.selection}
        <div class="sel-bar" aria-live="polite">
          <span class="mono"><strong>Selection {fmtSpanLocal(live.selection.b - live.selection.a)}</strong></span>
          {#if live.selStats}
            <span class="mono">average {fmtAmps(live.selStats.mean_a)}</span>
            <span class="mono">charge {(live.selStats.charge_c * 1e3).toFixed(live.selStats.charge_c < 0.01 ? 3 : 1)} mC</span>
            <span class="mono">peak {fmtAmps(live.selStats.max_a)}</span>
            <span class="mono">min {fmtAmps(live.selStats.min_a)}</span>
            {#if live.selStats.lost}<span class="mono warn">{live.selStats.lost} samples missing</span>{/if}
          {:else}
            <span class="faint">calculating…</span>
          {/if}
          <span class="spacer"></span>
          {@render selButtons()}
        </div>
      {/if}
      {#if live.message}<div class="info">{live.message}</div>{/if}

      <div class="chartwrap" class:holding>
        <CurrentChart x={chart.x} mn={chart.mn} mx={chart.mx} avg={chart.avg} version={chart.version} {log} {markers} {gaps} {cursor} {showBand} {showAvg} highlights={[...flashHighlights, ...busHighlight]}
          selection={live.selection} onselect={(r) => live.select(r)} endLabel={live.paused || live.held ? 'end' : 'now'} height={400}
          smooth={smoothing ? live.windowS : 0} hold={live.held != null} label="Current over time" onscale={chartScale}
          lens={magnifier.on ? { load: loadLens, timeOf: lensClock, onactive: (on) => (glass = on), onmoment: (t) => (moment = t), holding: live.held ? `Holding still · ${session ? 'recording' : 'measuring'} goes on` : undefined } : null} />
        {#if lanes.length}<ChipLanes {lanes} {scale} lit={busLit} onhover={(h) => (laneHover = h)} label="Chip lanes: bus messages in this window" />{/if}
        {@render logRows()}
      </div>
      <div class="legend" class:away={holding}>
        <button type="button" class="toggle" aria-pressed={showAvg} onclick={() => (showAvg = !showAvg)}><i class="sw line"></i>average</button>
        <button type="button" class="toggle" aria-pressed={showBand} onclick={() => (showBand = !showBand)}><i class="sw band"></i>min–max per pixel</button>
        <button type="button" class="toggle" aria-pressed={live.smooth} title="Scroll by the clock, 0.2 s behind, instead of jumping with each update. Off: moves with the data as it comes in."
          onclick={() => live.setSmooth(!live.smooth)}>smooth scrolling</button>
        <span><i class="sw tick"></i>log line</span>
        {#if flashHighlights.length}<span><i class="sw flash"></i>firmware flash</span>{/if}
        {#if bus.analyzer && bus.events.length}<label class="lanetog"><input type="checkbox" bind:checked={showLanes} onchange={() => setLanesPref(showLanes)} /> chip lanes</label>{/if}
        <span class="faint">Drag to select a range · click a log line to put the cursor there</span>
      </div>
    </section>{/if}
    {#if busPanel}<div class="bus" class:away={holding}><BusPanel /></div>{/if}
    </div>{/if}

    {#if logview.shown === 'list'}<div class="logwrap" class:holding>
      {#if shownTab === 'usb'}
        <UsbConsole head={logTabs} />
      {:else}
      <LogPanel lines={shownLines} selected={selected && selected.source === shownLines[0]?.source ? selected.seq : null} onselect={pickLine}
        timeOf={(l) => fmtClock(l.wall)} follow={!live.paused} near={holding ? moment : null} status={statusOf(shownSrc, shownLines.length)} head={manyTabs ? logTabs : undefined}
        empty={shownTab === 'main' ? 'No serial data yet' : 'No lines from this source yet'} />
      {/if}
    </div>{/if}
  </div>
</div>

{#snippet logRows()}
  {#if logview.shown === 'rows'}
    <LogAxis logs={axisLogs} {scale} {selected} onselect={pickLine} timeOf={(l) => fmtClock((l as LiveLine).wall)} live selection={live.selection}
      phase={startsRule} empty={live.lines.length ? 'No log lines in this window' : 'No serial data yet'} bind:marks={rowMarks} />
  {/if}
{/snippet}

{#snippet pausedBar()}
  {#if live.paused}
    <div class="sub-bar">
      <span><strong>Paused</strong> · {viewText}{live.loading ? ' · loading…' : ''}</span>
      <button class="btn small" type="button" onclick={() => live.resume()}><span class="dot ok"></span>Back to live</button>
      <span class="faint">Drag across the {strip ? 'timeline' : 'chart'} to select · the live buffer keeps the last 5 minutes</span>
    </div>
  {/if}
{/snippet}

{#snippet selButtons()}
  <button class="btn small" type="button" onclick={() => live.selection && live.zoomTo(live.selection)}>Zoom in</button>
  <button class="btn small ghost" type="button" onclick={() => (frame.saveOpen = true)}>Save…</button>
  <button class="btn small ghost icon" type="button" aria-label={clearLabel} title="{clearLabel} (Esc)" onclick={() => live.dismissSelection()}>×</button>
{/snippet}

{#snippet resetLine()}
  {#if session && resets?.count}
        <a class="sub bad" href={sessionHref({ id: session.id, project_id: bench.projectId })} title="Unexpected resets of the board in this recording: open the session to see them">⚠ {resets.count} {resets.count === 1 ? 'reset' : 'resets'} · {resets.groups.slice(0, 2).map((g) => `${g.count}× ${g.label}`).join(', ')}{resets.groups.length > 2 ? ', …' : ''}</a>
  {/if}
{/snippet}

{#snippet logTabs()}
  <div class="seg" role="group" aria-label="Log source">
    <button type="button" aria-pressed={shownTab === 'main'} title="The main log: phases, resets, wake reasons, the chart's markers" onclick={() => usb.setTab('main')}>{mainSrc && mainSrc.id !== 'usb' ? mainSrc.label : 'Log'}</button>
    {#each otherLogs as s (s.id)}
      <button type="button" aria-pressed={shownTab === s.id} class:off={s.use !== 'extra'} title={`${s.label}: ${USE_WORDS[s.use]}`} onclick={() => usb.setTab(s.id)}>{s.label}</button>
    {/each}
    {#if live.status?.sources.usb}
      <button type="button" aria-pressed={shownTab === 'usb'} onclick={() => usb.setTab('usb')}
        title="The board's own USB console">USB{#if live.status?.sources.usb?.wanted && live.status.sources.usb.menu && usb.tab !== 'usb'}<span class="badge" aria-label="menu waiting"></span>{/if}</button>
    {/if}
  </div>
{/snippet}

<style>
  .seg button.off { font-style: italic; }
  .badge { display: inline-block; width: 8px; height: 8px; margin-left: 6px; border-radius: 50%; background: var(--warn); }
  .lostrow { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 8px; }
  .lostrow .value { outline: none; }
  .reset { border: 0; background: none; padding: 4px; margin: -4px; color: var(--accent); cursor: pointer; font-size: var(--fs-small); font-weight: 500; }
  .reset:hover { text-decoration: underline; }
  .reset:disabled { opacity: 0.55; cursor: default; }
  .sub.bad { color: var(--rec); display: block; text-decoration: none; }
  a.sub.bad:hover { text-decoration: underline; }
  .page { max-width: 1680px; margin: 0 auto; padding: 16px 24px 24px; display: flex; flex-direction: column; gap: 16px; }
  .banner { display: flex; align-items: center; gap: 12px; padding: 10px 14px; border-radius: var(--r-panel); border: 1px solid var(--line); background: var(--panel); }
  .banner.warnb { border-color: var(--warn); background: var(--warn-bg); color: var(--warn); }
  .banner.bad { border-color: var(--rec); color: var(--rec); background: var(--rec-bg); }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }
  .body { display: flex; flex-wrap: wrap; gap: 16px; align-items: stretch; }
  .maincol { flex: 999 1 640px; min-width: 0; display: flex; flex-direction: column; gap: 16px; }
  .nometer .maincol, .nometer .logwrap { flex: 1 1 480px; }
  .chartpanel { min-width: 0; display: flex; flex-direction: column; }
  .sub-bar, .sel-bar, .info { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 16px; padding: 8px 16px; border-bottom: 1px solid var(--line); font-size: var(--fs-body); }
  .sub-bar { background: var(--raised); }
  .sel-bar { background: var(--sel); }
  .info { color: var(--muted); }
  .warn { color: var(--warn); }
  .chartwrap { position: relative; isolation: isolate; padding: 8px 12px 0 4px; }
  /* a finger holds the chart: the closest log lines stand right under it, and the page doesn't get shorter meanwhile */
  .legend.away, .bus.away, .chartwrap.holding :global(.lanes .foot) { display: none; }
  .logwrap.holding { margin-bottom: 100vh; }
  .bus:not(.away) { display: contents; }
  .legend { display: flex; flex-wrap: wrap; gap: 6px 16px; padding: 8px 16px 12px; font-size: var(--fs-small); color: var(--muted); }
  .legend span, .toggle { display: inline-flex; align-items: center; gap: 6px; }
  .toggle { border: 1px solid var(--line); border-radius: var(--r-control); background: transparent; color: var(--muted); padding: 3px 8px; cursor: pointer; font-size: var(--fs-small); }
  .lanetog { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
  .lanetog input { margin: 0; accent-color: var(--accent); }
  .toggle[aria-pressed='false'] { opacity: 0.5; text-decoration: line-through; }
  .sw { display: inline-block; }
  .sw.line { width: 16px; height: 2px; background: var(--current); }
  .sw.band { width: 16px; height: 10px; background: var(--current-band); }
  .sw.tick { width: 1px; height: 10px; background: var(--muted); }
  .sw.ph { width: 10px; height: 10px; border-radius: var(--r-tag); }
  .sw.flash { width: 12px; height: 10px; background: var(--firmware-bg); border-left: 2px solid var(--firmware); }
  /* As tall as the chart (and the Bus panel under it), never taller: its lines scroll */
  .logwrap { flex: 1 1 380px; min-width: 0; display: flex; min-height: 600px; contain: size; }
  .logwrap > :global(*) { flex: 1 1 0; }
  @media (pointer: coarse) {
    .toggle { min-height: 44px; }
    .reset { padding: 14px 12px; margin: -14px -12px; } /* a finger's size, without a taller tile */
  }
  :global(.u-select) { background: var(--sel) !important; box-shadow: inset 1px 0 0 var(--accent), inset -1px 0 0 var(--accent); }
  @media (max-width: 720px) {
    .page { padding: 12px; gap: 12px; }
    .kpis { gap: 8px; }
    .kpis :global(.kpi) { padding: 10px 12px; }
    .kpis :global(.kpi .value) { font-size: var(--fs-title); }
    .logwrap { min-height: 0; height: 420px; }
  }
</style>
