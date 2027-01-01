<script lang="ts">
  import { compareHref as compareLink, router, tabHref } from '../lib/router.svelte';
  import { tick, untrack } from 'svelte';
  import BatteryPanel from '../components/BatteryPanel.svelte';
  import CurrentChart from '../components/CurrentChart.svelte';
  import BusPanel from '../components/BusPanel.svelte';
  import ChipLanes from '../components/ChipLanes.svelte';
  import { batteryHours, batteryText } from '../lib/battery';
  import type { BusEvent, BusSource } from '../lib/bus.svelte';
  import type { Chip as BoardChip, Chips } from '../lib/busfold';
  import { library } from '../lib/chips.svelte';
  import { lanesFor, lanesPref, setLanesPref, type ChartScale, type LaneWindow } from '../lib/lanes';
  import LogAxis, { type AxisLog } from '../components/LogAxis.svelte';
  import LogPanel from '../components/LogPanel.svelte';
  import LogViewSwitch from '../components/LogViewSwitch.svelte';
  import SessionMore from '../components/frame/SessionMore.svelte';
  import MagnifierButton from '../components/MagnifierButton.svelte';
  import MoveSession from '../components/MoveSession.svelte';
  import PhaseTable from '../components/PhaseTable.svelte';
  import RulesEditor from '../components/RulesEditor.svelte';
  import WhatIf from '../components/WhatIf.svelte';
  import { api, moduleBadges, type BatteryForm, type BusWindow, type PhasesResult, type ResetGroup, type SessionDetail, type SessionEvent, type SessionLogLine, type SessionStats, type Trace } from '../lib/api';
  import TimelineStrip from '../components/TimelineStrip.svelte';
  import { sessionWarnings, type SessionWiring } from '../lib/buswords';
  import { boardOf, fmtAmps, fmtBytes, fmtCharge, fmtClock, fmtLife, fmtSessionTime as fmtTime, fmtSpan as fmtSpanUs, fmtSpanMs, fmtStarted, plural } from '../lib/format';
  import { gapSpans, withGaps } from '../lib/loggaps';
  import { sameLine, startsPhase, toneOf, type Line } from '../lib/logrows';
  import { logview } from '../lib/logview.svelte';
  import { markBanner } from '../lib/computerwords';
  import { archive } from '../lib/archive.svelte';
  import { fromTrace, lensTime, type Loader } from '../lib/lens';
  import { frame } from '../lib/frame.svelte';
  import { magnifier } from '../lib/magnifier.svelte';
  import { sessionList } from '../lib/sessionlist.svelte';
  import { archivedOf } from '../lib/archivewords';
  import { indexAt, live, type LiveLine, type Range } from '../lib/live.svelte';
  import { ALL, statsFor, typeViews, usable } from '../lib/cycletypes';
  import { hasCurrent } from '../lib/signals';
  import type { ChartBand, ChartCursor, ChartMark, DraftRule, StripRow } from '../lib/types';
  import { ruleOf } from '../lib/rules';
  import { outside as outsideClose } from '../lib/outside';
  import { place } from '../lib/place';
  import { otherColor } from '../lib/palette';

  let { id }: { id: number } = $props();

  const POINTS = 1600;
  /** Log lines loaded for the rows under the chart, and shown in the list. */
  const ROW_LINES = 20000;
  const LIST_LINES = 2000;

  let s = $state<SessionDetail | null>(null);
  let error = $state('');
  let total = $state<SessionStats | null>(null);

  // main chart
  let view = $state<Range>({ a: 0, b: 1 });
  let zoomStack = $state<Range[]>([]);
  let trace = $state<Trace | null>(null);
  let tx: number[] = $state.raw([]);
  let tmn: (number | null)[] = $state.raw([]);
  let tmx: (number | null)[] = $state.raw([]);
  let tavg: (number | null)[] = $state.raw([]);
  let version = $state(0);
  let loading = $state(false);
  let viewStats = $state<SessionStats | null>(null);
  let selection = $state<Range | null>(null);
  let selStats = $state<SessionStats | null>(null);
  let log = $state(true);
  let showBand = $state(true);
  let showAvg = $state(true);

  // overview strip
  let ox: number[] = $state.raw([]);
  let omn: (number | null)[] = $state.raw([]);
  let omx: (number | null)[] = $state.raw([]);
  let oavg: (number | null)[] = $state.raw([]);
  let oversion = $state(0);

  // log + events
  let lines = $state.raw<LiveLine[]>([]);
  let linesCapped = $state(false);
  /** The other logs' lines, by source. */
  let otherLines = $state.raw<Record<string, LiveLine[]>>({});
  let logTab = $state('');
  /** What the rows under the chart ask of it. */
  let rowMarks = $state.raw<ChartMark[]>([]);
  let gutter = $state(72);
  /** The moment under the magnifier. */
  let moment = $state<number | null>(null);
  const holding = $derived(frame.phone && moment != null);
  let selected = $state<LiveLine | null>(null);
  let events = $state<SessionEvent[]>([]);
  let logGaps = $state.raw<SessionEvent[]>([]);
  let gapEvents = $state.raw<SessionEvent[]>([]);
  /** Under-voltage, a slowed CPU or urgent heat on the tracker's computer during the recording ("computer" events). */
  let computerMarks = $state.raw<SessionEvent[]>([]);
  let eventTab = $state<'wake' | 'other'>('wake');

  // the logic analyzer's messages stored with the session, for what the chart shows
  let busEvents = $state.raw<BusEvent[]>([]);
  let busWindows = $state.raw<BusWindow[]>([]);
  let busMore = $state(false);
  let busChips = $state<Chips>({});
  let busShade = $state<{ a: number; b: number; label: string } | null>(null);
  let laneHover = $state<{ a: number; b: number; label: string } | null>(null);
  let scale = $state<ChartScale | null>(null);
  let showLanes = $state(lanesPref());

  // editing
  let editing = $state(false);
  let editName = $state('');
  let editNotes = $state('');
  let moving = $state(false);

  // phases
  let phasesRes = $state.raw<PhasesResult | null>(null);
  let phaseMode = $state<'avg' | 'cycle'>('avg');
  /** The shown cycle of the chosen type (index in its list), when picked with the stepper or the table. */
  let cycleSel = $state<number | null>(null);
  let awakeOnly = $state(true);
  /** The chosen cycle type ('' = all wakes), remembered per phase-rule profile. */
  let typeKey = $state(ALL);
  let rulesOpen = $state(false);
  let rulesTab = $state<'phases' | 'types'>('phases');
  let draft = $state<DraftRule | null>(null);
  let ctx = $state<{ x: number; y: number; line: LiveLine } | null>(null);
  let lastPhaseLoad = 0;
  let phaseStyle = $state<'bands' | 'lines' | 'off'>(loadPref('phaseStyle', 'bands') as 'bands' | 'lines' | 'off');
  let overviewPhases = $state<boolean | null>(null); // null = automatic (off when crowded)

  function loadPref(key: string, fallback: string): string {
    try {
      return localStorage.getItem(key) ?? fallback;
    } catch {
      return fallback;
    }
  }
  function setPhaseStyle(v: 'bands' | 'lines' | 'off') {
    phaseStyle = v;
    try {
      localStorage.setItem('phaseStyle', v);
    } catch {
      /* storage blocked */
    }
  }

  const WINDOWS: [number, string][] = [[1, '1 s'], [10, '10 s'], [60, '1 min'], [600, '10 min'], [3600, '1 h']];
  let rangeMode = $state<'time' | 'cycle'>(loadPref('rangeMode', 'time') === 'cycle' ? 'cycle' : 'time');
  function setRangeMode(m: 'time' | 'cycle') {
    rangeMode = m;
    try {
      localStorage.setItem('rangeMode', m);
    } catch {
      /* storage blocked */
    }
    if (m === 'cycle') goCycle(cycleIdx ?? 0);
    else cycleSel = null;
  }
  function setWindow(w: number) {
    const mid = (view.a + view.b) / 2;
    const width = Math.min(w, duration);
    const a = Math.max(0, Math.min(mid - width / 2, duration - width));
    setView({ a, b: a + width });
  }

  let token = 0;
  let selToken = 0;

  /** It recorded current. Without: the timeline strip instead of the chart, durations instead of charges, and times to the
   *  millisecond (its clock is the PC's). */
  const cur = $derived(hasCurrent(s));
  const fmtSessionTime = (t: number, sp = 60) => fmtTime(t, cur ? sp : Math.max(sp, 0.5));
  const fmtSpan = (d: number) => (cur ? fmtSpanUs(d) : fmtSpanMs(d));
  /** Wakes are found in the current: without it there's only the rest. */
  const shownEvents = $derived(cur ? eventTab : 'other');
  const duration = $derived(s?.duration_s ?? 0);
  const P = $derived(s?.sample_period_s ?? 1e-5);
  /** The analyzer stored messages (or decoded stretches) with this session. */
  const hasBus = $derived(!!(s?.events.i2c || s?.events.spi || s?.events.bus_window));
  $effect(() => {
    const dev = s?.revision_id;
    if (!hasBus) return;
    library.ensure();
    if (dev != null) api.busChips(dev).then((c) => (busChips = c)).catch(() => {});
  });
  /** The analyzer's wires didn't look right when this was recorded. */
  const wireWarnings = $derived(sessionWarnings((s?.config.bench as { wiring?: SessionWiring } | undefined)?.wiring, (t) => fmtClock(t).slice(0, 8)));
  const lanes = $derived(showLanes ? lanesFor(busEvents, busChips, (i) => i * P) : []);
  const laneWindows = $derived<LaneWindow[]>(busWindows.map((w) => ({ a: w.start_idx * P, b: (w.end_idx ?? w.start_idx) * P, missed: w.missed })));
  const busHighlights = $derived([busShade, laneHover].filter((h) => h != null));
  const decodedText = $derived.by(() => {
    const done = busWindows.filter((w) => !w.missed).length, missed = busWindows.length - done;
    return `stored with the recording${busWindows.length ? ` · ${done} stretch${done === 1 ? '' : 'es'} decoded here${missed ? `, ${missed} missed` : ''}` : ''}`;
  });
  const noBusText = (w: BusWindow) => (w.not_stored ? `No bus messages here. This part wasn't stored: ${w.missed}${w.missed?.includes('disk') ? ' (Settings › Storage)' : ''}.`
    : `No bus messages here. The analyzer couldn't decode this part: ${w.missed}.`);
  const busSource = $derived<BusSource>({
    events: busEvents,
    chips: busChips,
    msPerIdx: P * 1000,
    clock: (idx) => fmtSessionTime(idx * P, Math.min(span, 10)),
    status: decodedText,
    summary: `${busEvents.length}${busMore ? '+ (the first ones: zoom in for all)' : ''} messages in view`,
    empty: busWindows.some((w) => w.missed)
      ? noBusText(busWindows.find((w) => w.missed)!)
      : busWindows.length ? 'No bus traffic in this part of the recording (the analyzer decoded it, the bus was quiet).'
        : !cur ? 'Nothing decoded in this part of the recording.' : 'Nothing decoded in this part of the recording (only around wakes, see Settings → Modules: Decode in recordings).',
    board: s ? boardOf(s) ?? undefined : undefined,
    setChip: s?.revision_id != null ? saveBusChip : undefined,
    onhover: (h) => (busShade = h ? { a: h.a * P, b: h.b * P, label: h.label } : null),
  });
  async function saveBusChip(key: string, chip: BoardChip) {
    const dev = s?.revision_id;
    if (dev == null) return;
    const next = { ...busChips };
    const name = (chip.name ?? '').trim();
    const c = { ...(name ? { name } : {}), ...(chip.type ? { type: chip.type } : {}), ...(chip.switch != null ? { switch: chip.switch } : {}) };
    if (Object.keys(c).length) next[key] = c;
    else delete next[key];
    busChips = await api.setBusChips(dev, next);
  }
  const span = $derived(view.b - view.a);
  // The overview only marks the visible range once you've zoomed in.
  const wholeView = $derived(view.a <= 1e-3 && view.b >= duration - 1e-3);
  const wakes = $derived(events.filter((e) => e.kind === 'wake'));
  // Resets come grouped from the session (one row per group), not one row each.
  const others = $derived([...events.filter((e) => e.kind !== 'wake' && e.kind !== 'reset' && e.kind !== 'log_gap'), ...logGaps]);
  const resets = $derived(s?.resets ?? { count: 0, groups: [] });
  const resetTimes = $derived(resets.groups.flatMap((g) => g.times));
  /** Which reset of each group a click on its row shows next. */
  let resetStep = $state<Record<number, number>>({});
  const otherRows = $derived(
    [...others.map((e) => ({ t: e.t, e, g: null as ResetGroup | null, gi: -1 })), ...resets.groups.map((g, gi) => ({ t: g.first_t, e: null, g, gi }))]
      .sort((x, y) => x.t - y.t),
  );
  function showReset(t: number) {
    // The lead-up matters: a few seconds before it, a moment after.
    setView({ a: Math.max(0, t - 3), b: Math.min(duration, t + 1) });
  }
  function stepReset(gi: number) {
    const g = resets.groups[gi];
    const k = resetStep[gi] ?? 0;
    showReset(g.times[k % g.times.length]);
    resetStep = { ...resetStep, [gi]: (k + 1) % g.times.length };
  }
  const resetText = (g: ResetGroup) => `${g.count}× ${g.label}`;

  // firmware flashes by the tracker (uploads from PlatformIO) --------------------------------------------------
  const flashes = $derived(events.filter((e) => e.kind === 'flash'));
  const flashHighlights = $derived(flashes.map((e) => ({ a: e.t, b: e.end_t ?? e.t, label: `flash ${String(e.data.version ?? '')}`.trim() })));
  const str = (v: unknown) => (v == null ? '' : String(v));
  /** Compare the last cycle (of the chosen type) before a flash with the first one after it. */
  function beforeAfterHref(e: SessionEvent): string | null {
    const end = e.end_t ?? e.t;
    const before = insts.filter((c) => c.t1 <= e.t).at(-1);
    const after = insts.find((c) => c.t0 >= end);
    if (!before || !after) return null;
    let h = compareLink(`a=${id}:${before.k + 1}&b=${id}:${after.k + 1}`);
    if (tview?.key) h += `&type=${encodeURIComponent(tview.key)}`;
    return h;
  }
  /** Cycles card: what woke them, grouped (all cycles, like the count next to it). */
  const wokenBy = $derived.by(() => {
    const n: Record<string, number> = {};
    for (const c of phasesRes?.cycles ?? []) if (c.wake) n[c.wake] = (n[c.wake] ?? 0) + 1;
    return Object.entries(n).sort((a, b) => b[1] - a[1]);
  });
  const voltage = $derived(!cur ? '' : typeof s?.config.voltage_mv === 'number' ? `${((s.config.voltage_mv as number) / 1000).toFixed(2)} V` : 'voltage not set by this session');

  async function loadEvents() {
    // the log's gaps on their own: a long recording has more wakes than one answer holds
    const [e, g, cg, pc] = await Promise.all([api.events(id).catch(() => null), s?.events.log_gap ? api.events(id, 'log_gap').catch(() => null) : [],
      s?.events.gap ? api.events(id, 'gap').catch(() => null) : [], s?.events.computer ? api.events(id, 'computer').catch(() => null) : []]);
    if (e) events = e;
    if (g) logGaps = g;
    if (cg) gapEvents = cg;
    if (pc) computerMarks = pc;
  }

  async function loadSession(first = false) {
    try {
      const prevDur = s?.duration_s ?? 0;
      s = await api.session(id);
      // a link that didn't know the session's project (Settings › Storage): open it inside its own
      if (s.project_id != null && router.route.name === 'session' && router.route.id !== s.project_id) {
        const q = router.route.query.toString();
        location.replace(`#/p/${s.project_id}/sessions/${id}${q ? `?${q}` : ''}`);
      }
      error = '';
      if (first) {
        view = { a: 0, b: Math.max(s.duration_s, 0.001) };
        void loadView();
        void loadOverview();
        if (hasCurrent(s)) api.sessionStats(id).then((t) => (total = t)).catch(() => {});
        void loadEvents();
        void loadPhases();
      } else if (s.status === 'running') {
        if (Date.now() - lastPhaseLoad > 15000) void loadPhases();
        // Keep following the end when the whole session (or its end) is in view.
        if (Math.abs(view.b - prevDur) < 0.5 && s.duration_s > prevDur) {
          view = { a: zoomStack.length ? view.a : 0, b: s.duration_s };
          void loadView();
        }
        void loadOverview();
        api.sessionStats(id).then((t) => (total = t)).catch(() => {});
        void loadEvents();
      }
    } catch (e) {
      error = (e as Error).message;
    }
  }

  // Runs once per session id. untrack: loadSession reads `s`, which must not make this effect re-run.
  $effect(() => {
    void id;
    untrack(() => {
      zoomStack = [];
      selection = null;
      selected = null;
      void loadSession(true);
    });
    const t = setInterval(() => {
      if (untrack(() => s?.status) === 'running') void loadSession();
    }, 3000);
    return () => clearInterval(t);
  });

  async function loadPhases() {
    const first = phasesRes == null;
    lastPhaseLoad = Date.now();
    phasesRes = await api.phases(id).catch(() => null);
    if (phasesRes?.profile) {
      const k = loadPref(`pst.type.${phasesRes.profile.id}`, ALL);
      typeKey = phasesRes.types.some((t) => t.name === k) ? k : ALL;
    }
    if (first && rangeMode === 'cycle' && phasesRes?.cycles.length) goCycle(Math.max(0, centerCycle));
  }

  async function loadOverview() {
    if (!s || s.duration_s <= 0 || !hasCurrent(s)) return;
    const t = await api.trace(id, 0, s.duration_s, 800).catch(() => null);
    if (!t) return;
    ox = t.x;
    omn = t.min;
    omx = t.max;
    oavg = t.mean;
    oversion++;
  }

  /** The logs stored with it, the main one first. */
  const logSources = $derived([...(s?.log_sources ?? [])].sort((p, q) => Number(q.main) - Number(p.main)));
  const hasLog = $derived(logSources.some((x) => x.lines > 0));
  /** Lines with a number that stays the same whatever part is loaded: its moment (10 µs), and which one of that moment. */
  function toLines(u: SessionLogLine[]): LiveLine[] {
    let at = -1;
    let k = 0;
    return u.map((l) => {
      const m = Math.round(l.t * 1e5);
      k = m === at ? k + 1 : 0;
      at = m;
      return { source: l.source, seq: m * 100 + k, wall: Date.parse(l.wall) / 1000, sample_idx: l.sample_idx, text: l.text, x: l.t };
    });
  }
  // the rows take more lines than the list
  let had = logview.shown;
  $effect(() => {
    if (logview.shown === had) return;
    had = logview.shown;
    if (linesCapped || had === 'list') untrack(() => void loadView());
  });

  async function loadView() {
    if (!s) return;
    const my = ++token;
    loading = true;
    const most = logview.shown === 'rows' ? ROW_LINES : LIST_LINES;
    const a = Math.max(0, view.a);
    const b = Math.min(Math.max(s.duration_s, a + 1e-4), view.b);
    try {
      const [t, st, u, bu] = await Promise.all([
        cur ? api.trace(id, a, b, POINTS) : null,
        cur ? api.sessionStats(id, a, b).catch(() => null) : null,
        Promise.all(logSources.map((x) => (x.lines ? api.sessionLines(id, a, b, most, '', x.id).catch(() => []) : []))),
        hasBus ? api.sessionBus(id, a, b).catch(() => null) : Promise.resolve(null),
      ]);
      if (my !== token) return;
      busEvents = bu?.messages ?? [];
      busWindows = bu?.windows ?? [];
      busMore = bu?.more ?? false;
      trace = t;
      tx = t?.x ?? [];
      tmn = t?.min ?? [];
      tmx = t?.max ?? [];
      tavg = t?.mean ?? [];
      version++;
      viewStats = st;
      const logs = u.map(toLines);
      const main = Math.max(0, logSources.findIndex((x) => x.main));
      linesCapped = (logs[main]?.length ?? 0) >= most;
      lines = logs[main] ?? [];
      otherLines = Object.fromEntries(logSources.flatMap((x, i) => (i === main ? [] : [[x.id, logs[i]]])));
    } catch (e) {
      if (my === token) error = (e as Error).message;
    } finally {
      if (my === token) loading = false;
    }
  }

  function setView(r: Range, push = true, keepCycle = false) {
    if (!keepCycle) cycleSel = null;
    const a = Math.max(0, Math.min(r.a, r.b));
    const b = Math.min(duration, Math.max(r.a, r.b));
    if (b - a < 2e-4) return;
    if (push) zoomStack = [...zoomStack, { ...view }];
    view = { a, b };
    selection = null;
    selStats = null;
    void loadView();
  }

  function zoomOut() {
    const prev = zoomStack.at(-1);
    if (!prev) return;
    zoomStack = zoomStack.slice(0, -1);
    setView(prev, false);
  }

  function pan(dir: number) {
    const w = span;
    let a = view.a + dir * w * 0.5;
    a = Math.max(0, Math.min(a, duration - w));
    setView({ a, b: a + w }, false);
  }

  async function select(r: Range) {
    selection = r;
    selStats = null;
    const my = ++selToken;
    if (!cur) return; // how long it is, and what's in it: no need to ask
    const st = await api.sessionStats(id, r.a, r.b).catch(() => null);
    if (my === selToken) selStats = st;
  }

  function showEvent(e: SessionEvent) {
    const end = e.end_t ?? e.t + 0.05;
    const pad = Math.max(0.05, (end - e.t) * 0.08);
    setView({ a: e.t - pad, b: end + pad });
  }

  function stepWake(dir: number) {
    const mid = (view.a + view.b) / 2;
    const list = dir > 0 ? wakes.filter((w) => w.t > mid + 1e-6) : wakes.filter((w) => (w.end_t ?? w.t) < mid - 1e-6).reverse();
    const w = list[0];
    if (w) showEvent(w);
  }

  const listed = $derived(lines.length > LIST_LINES ? lines.slice(0, LIST_LINES) : lines);
  const ticks = $derived(lines.map((l) => l.x).filter((x): x is number => x != null));
  /** On the chart: the lines that have a row, or all of the list's. */
  const markers = $derived<ChartMark[]>(logview.shown === 'rows' ? rowMarks : listed.map((l) => ({ x: l.x!, tone: toneOf(l) })));
  // where lines of the log on this page (the main one) were lost, among the lines in view
  function gapsOf(source: unknown, until: number): LiveLine[] {
    return logGaps.filter((e) => e.data.source === source && e.end_t != null && e.end_t > view.a && e.t < until)
      .map((e) => ({ source: String(e.data.source), seq: -1 - Math.round(e.t * 1e5), wall: 0, sample_idx: null, text: '', x: e.t, gap: { end: e.end_t!, reason: str(e.data.reason) } }));
  }
  const gapRows = $derived(gapsOf(s?.config.main_log, linesCapped ? (lines.at(-1)?.x ?? view.b) : view.b));
  const tab = $derived(logSources.find((x) => x.id === logTab && !x.main));
  const shownLines = $derived(tab ? withGaps(otherLines[tab.id] ?? [], gapsOf(tab.id, view.b)) : withGaps(listed, gapRows.filter((g) => listed.length === lines.length || g.x! < listed[listed.length - 1].x!)));
  const axisLogs = $derived.by<AxisLog[]>(() => logSources.filter((x) => x.main || x.lines > 0)
    .map((x) => ({ id: x.id, label: x.main ? `${x.label} · main log` : x.label, main: x.main, lines: x.main ? withGaps(lines, gapRows) : withGaps(otherLines[x.id] ?? [], gapsOf(x.id, view.b)) })));
  const gaps = $derived(gapSpans(gapRows));
  function pickLine(l: Line) {
    if (l.gap && l.x != null) void select({ a: Math.max(0, l.x), b: Math.min(duration, l.gap.end) });
    else selected = sameLine(selected, l) ? null : (l as LiveLine);
  }

  // phases -----------------------------------------------------------------------------------------------------
  const rules = $derived(phasesRes?.profile?.rules ?? []);
  /** The rules are its project's (or its revision's own); a session without a project shows a preset, not edited here. */
  const canEditRules = $derived(phasesRes?.profile?.project_id != null);
  const cycles = $derived(phasesRes?.cycles ?? []);
  const views = $derived(typeViews(phasesRes));
  const tview = $derived(views.find((v) => v.key === typeKey) ?? views[0]);
  /** The cycles the stepper goes through: all wakes, or the chosen type's cycles. */
  const insts = $derived(tview?.instances ?? []);
  const sleepRule = $derived(phasesRes?.sleep_rule ?? -1);
  /** All wakes, averaged by the api. */
  const allStats = $derived(statsFor(phasesRes, ALL));
  // Whole-wake types for the Cycles KPI ("104 Measure only · 36 Upload").
  const wakeTypes = $derived(views.filter((v) => v.key !== ALL && v.kind === 'wake' && !v.error));
  function setType(k: string) {
    if (k === '__edit') {
      rulesTab = 'types';
      draft = null;
      rulesOpen = true;
      return;
    }
    typeKey = k;
    try {
      if (phasesRes?.profile) localStorage.setItem(`pst.type.${phasesRes.profile.id}`, k);
    } catch { /* storage blocked */ }
    cycleSel = null;
    goCycle(0);
  }
  const bands = $derived.by<ChartBand[]>(() => {
    const inView = cycles.filter((c) => c.end_t > view.a && c.t < view.b);
    if (inView.length > 400) return [];
    const out: ChartBand[] = [];
    for (const c of inView) for (const p of c.phases) if (p[2] > view.a && p[1] < view.b) out.push({ a: p[1], b: p[2], color: rules[p[0]]?.color ?? otherColor(), label: rules[p[0]]?.name });
    return out;
  });
  const stripRows = $derived<StripRow[]>([...(cycles.length ? [{ label: 'phases', spans: bands }] : []), ...(cycles.length && logview.shown === 'rows' ? [] : [{ label: 'log', ticks, gaps, tick: '--muted' }])]);

  const startsRule = $derived(startsPhase(rules));
  /** The wakes, for the rows: from the phase rules, else from the current. */
  const wakeSpans = $derived((cycles.length ? cycles.map((c) => ({ a: c.t, b: c.end_t })) : cur ? wakes.map((w) => ({ a: w.t, b: w.end_t ?? w.t })) : []).filter((w) => w.b > view.a && w.a < view.b));
  const wakeStarts = $derived(wakeSpans.map((w) => w.a));
  // Overview: one thin strip for all cycles, unless that gets too crowded to read.
  const overviewCrowded = $derived(cycles.length > 300);
  const showOverviewPhases = $derived(overviewPhases ?? !overviewCrowded);
  const overviewBands = $derived.by<ChartBand[]>(() => {
    if (!showOverviewPhases) return [];
    const out: ChartBand[] = [];
    for (const c of cycles) for (const p of c.phases) out.push({ a: p[1], b: p[2], color: rules[p[0]]?.color ?? otherColor() });
    return out;
  });

  const centerCycle = $derived.by(() => {
    const mid = (view.a + view.b) / 2;
    return insts.findIndex((c) => c.t0 <= mid && mid < c.t1);
  });
  const cycleIdx = $derived(cycleSel ?? (centerCycle >= 0 ? centerCycle : null));
  const cycle = $derived(cycleIdx != null ? (insts[cycleIdx] ?? null) : null);
  /** Compare this cycle of the chosen type with another one of that type; a stretch or period is lined up on
   *  the phase it begins at. */
  const compareHref = $derived.by(() => {
    let h = compareLink(`a=${id}:${(cycle?.k ?? 0) + 1}&b=${id}`);
    if (!tview?.key) return h;
    h += `&type=${encodeURIComponent(tview.key)}`;
    const begin = phasesRes?.profile?.types.find((t) => t.name === tview.key)?.begin;
    if (begin && tview.kind !== 'wake') h += `&align=${encodeURIComponent(`phase:${begin}`)}`;
    return h;
  });
  /** Awake | Whole only makes sense for a whole wake, and needs the current to know which phase is the sleep. Without it
   *  one of the cycle's own phases can be shown instead. */
  const canAwake = $derived(tview?.kind === 'wake' && cur);
  let onlyPhase = $state<number | null>(null);
  const phasesThere = $derived(cur ? [] : rules.map((r, rule) => ({ rule, name: r.name })).filter((p) => insts.some((c) => c.phases.some((x) => x.rule === p.rule))));
  /** Seconds of the shown part of a cycle: the picked phase when it has it, else the whole. */
  function partOf(c: (typeof insts)[number]): [number, number] {
    const ps = !cur && onlyPhase != null ? c.phases.filter((p) => p.rule === onlyPhase) : [];
    return ps.length ? [ps[0].t, ps[ps.length - 1].end_t] : [c.t0, c.t1];
  }

  function goCycle(i: number) {
    const c = insts[i];
    if (!c) return;
    phaseMode = 'cycle';
    // Awake: up to its sleep phase (the last one, for a period).
    const sleep = canAwake ? [...c.phases].reverse().find((p) => p.rule === sleepRule) : undefined;
    const [from, to] = partOf(c);
    const end = awakeOnly && sleep ? sleep.t : to;
    const pad = Math.max(tview?.kind === 'stretch' ? 0.005 : 0.05, (end - from) * 0.03);
    // Up to the cycle's end: the next wake starts right there, so no padding on that side (it would show it).
    setView({ a: from - pad, b: end >= c.t1 ? c.t1 : end + pad }, true, true);
    cycleSel = i;
  }

  function ruleFromLine(line: LiveLine): DraftRule {
    const rule = ruleOf(line.text);
    // Insert after the phase this line falls in (rules are in time order).
    let insertAt = rules.length;
    const t = line.x;
    if (t != null) {
      const c = cycles.find((cc) => cc.t <= t && t < cc.end_t);
      const p = c?.phases.find((pp) => pp[1] <= t && t < pp[2]);
      if (p) insertAt = p[0] + 1;
    }
    return { rule, insertAt };
  }
  const cursor = $derived.by<ChartCursor>(() => {
    void version;
    if (!selected || selected.x == null) return null;
    const i = indexAt(tx, selected.x);
    return { x: selected.x, title: cur ? `${fmtSessionTime(selected.x, 1)} · ${fmtAmps(i >= 0 ? tavg[i] : null)}` : fmtSessionTime(selected.x, 1), text: selected.text };
  });

  const sourceText = $derived.by(() => {
    if (!trace) return '';
    const res = trace.tier === 'raw' ? (trace.bucket_s <= 1.01e-5 ? 'raw 10 µs samples' : `raw data, ${fmtSpan(trace.bucket_s)} per point`) : `${trace.tier} summaries, ${fmtSpan(trace.bucket_s)} per point`;
    const from = trace.source === 'live' ? ' (live buffer)' : trace.source === 'parquet' ? ' (stored raw)'
      : trace.source === 'share' ? ' (read from the share)' : '';
    return res + from;
  });

  /** The samples around the pointer, for the magnifier on the chart. */
  const loadLens = $derived.by<Loader>(() => {
    const sid = id;
    return (a, b, points, signal) => api.trace(sid, a, b, points, signal).then(fromTrace);
  });

  // the archive (archive.py): one button, Archive or Fetch back all; the page follows the step and reloads after it
  $effect(() => archive.watch(() => { void loadSession(); void loadView(); void sessionList.load(); }));
  const archived = $derived(s ? archivedOf(s.config) : null);
  const archiving = $derived(s ? archive.pending(s.id) : null);
  let archiveMsg = $state('');
  async function archiveOrFetch() {
    if (!s) return;
    archiveMsg = '';
    try {
      if (archived) await api.fetchBack(s.id);
      else await api.archiveSessions([s.id]);
      await archive.poke();
    } catch (e) {
      archiveMsg = (e as Error).message;
    }
  }

  // the phone's top row has the session's name
  $effect(() => {
    frame.sessionName = s?.name ?? '';
    return () => (frame.sessionName = '');
  });

  let top = $state<HTMLElement>();
  /** Focus goes along to what "More" opened. */
  const focusIn = (sel: string) => tick().then(() => top?.querySelector<HTMLElement>(sel)?.focus());
  function edit() {
    editName = s?.name ?? '';
    editNotes = s?.notes ?? '';
    editing = true;
    void focusIn('.edit input');
  }
  function move() {
    moving = true;
    void focusIn('.move select');
  }

  async function saveEdit(e: SubmitEvent) {
    e.preventDefault();
    try {
      await api.patchSession(id, { name: editName.trim() || s?.name, notes: editNotes });
      editing = false;
      await loadSession();
      s = await api.session(id);
      void sessionList.load();
    } catch (err) {
      error = (err as Error).message;
    }
  }

  async function remove() {
    try {
      await api.deleteSession(id);
      void sessionList.load();
      location.hash = router.projectId != null ? tabHref(router.projectId, 'sessions') : '#/';
    } catch (err) {
      error = (err as Error).message;
    }
  }

  const avg = $derived(s?.avg_current_a ?? null);
  const rawText = $derived(s && cur ? Object.entries(s.raw).map(([k, v]) => `${k} ${fmtBytes(v.bytes)}`).join(' · ') || 'no raw data' : '');
  const mainLines = $derived(s?.log_sources.find((x) => x.main)?.lines ?? 0);
  const gapCount = $derived(s?.events.gap ?? 0);
  // samples the meter dropped because the PC didn't read them in time (capture counts their time as gaps)
  const missed = $derived.by(() => {
    const g = gapEvents.filter((e) => e.data.reason === 'samples_missed' && e.end_t != null);
    return { n: g.length, s: g.reduce((a, e) => a + (e.end_t! - e.t), 0) };
  });
  const computerBanner = $derived(markBanner(computerMarks, () => null));
</script>

<div class="page" bind:this={top}>
  {#if error}<div class="banner bad">{error}</div>{/if}
  {#if s}
    <div class="titlebar">
      <div class="title">
        {#if editing}
          <form class="edit" onsubmit={saveEdit}>
            <input class="input" type="text" bind:value={editName} aria-label="Session name" />
            <input class="input" type="text" bind:value={editNotes} placeholder="Notes" aria-label="Notes" />
            <button class="btn primary" type="submit">Save</button>
            <button class="btn ghost" type="button" onclick={() => (editing = false)}>Cancel</button>
          </form>
        {:else}
          <h1><span class="nm">{s.name}</span> {#if s.kind}<span class="badge {s.kind}">{s.kind}</span>{:else}<span class="badge mod">without current</span>{/if}
            {#if s.status === 'running'}<span class="badge rec">recording</span>{/if}
            {#if s.status === 'interrupted'}<span class="badge warn">interrupted</span>{/if}
            {#if archived}<span class="badge arch" title="Its full-rate files are on the share">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="5" rx="1"></rect><path d="M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9M10 13h4"></path></svg>archived</span>{/if}
            {#if archiving}<span class="badge mod" role="status">{archiving === 'fetch' ? 'fetching back…' : archiving === 'step_down' ? 'dropping 10 ms…' : 'archiving…'}</span>{/if}
            {#each moduleBadges(s.modules) as b (b.label)}<span class="badge mod" title={b.title}>{b.label}</span>{/each}
          </h1>
          <div class="meta">#{s.id} · {#if boardOf(s) && s.project_id != null}<a class="board" href={tabHref(s.project_id, 'hardware', s.revision_id)}>{boardOf(s)}</a>{s.revision_name && s.revision_name !== s.project_name ? ` (${s.revision_name})` : ''}{' · '}{/if}{fmtStarted(s.started_at)} · {fmtSpan(s.duration_s)}{voltage ? ` · ${voltage}` : ''}{s.notes ? ` · ${s.notes}` : ''}</div>
        {/if}
      </div>
      {#if !editing}
        <SessionMore {s} rulesWhy={canEditRules ? '' : phasesRes ? 'Move the session to a project first: the rules are a project’s' : 'Loading…'}
          onrules={() => { draft = null; rulesTab = 'phases'; rulesOpen = true; }} onedit={edit} onmove={move} onarchive={archiveOrFetch} ondelete={remove} />
      {/if}
    </div>

    {#if moving}<MoveSession session={s} onclose={() => (moving = false)} />{/if}
    {#if archiving && archive.now?.busy?.id === s.id && archive.now.busy.step === 'waiting'}
      <p class="archnote small muted" role="status">{archiving === 'fetch' ? 'Fetch back' : 'Archive'} waits until the recording has ended.</p>
    {/if}
    {#if archiveMsg}<div class="banner warn" role="alert">{archiveMsg}</div>{/if}

    {#if missed.n}
      <div class="banner warn" role="status"><strong>Current missing:</strong> {fmtSpan(missed.s)} in {missed.n} {missed.n === 1 ? 'gap' : 'gaps'}. The PPK2 dropped
        those samples because the PC didn't read them in time: it was too busy. The duration counts that time; the charge and the averages leave it out.</div>
    {/if}
    {#if computerBanner}
      <div class="banner warn" role="status"><strong>{computerBanner.head}</strong> {computerBanner.text}</div>
    {/if}

    <section class="kpis" aria-label="Summary">
      {#if cur}
      <div class="kpi"><div class="label">Average current</div><div class="value">{fmtAmps(avg)}</div><div class="sub">whole session</div></div>
      <div class="kpi"><div class="label">Charge</div><div class="value">{fmtCharge(s.charge_c)}</div><div class="sub">{((s.charge_c ?? 0) / 3.6).toFixed(2)} mAh</div></div>
      {:else}
      <div class="kpi"><div class="label">Recorded</div><div class="value">{s.recorded.join(', ') || '–'}</div><div class="sub">no current was recorded</div></div>
      <div class="kpi"><div class="label">Typical cycle</div><div class="value">{allStats?.duration_s.typical != null ? fmtSpan(allStats.duration_s.typical) : '–'}</div>
        <div class="sub">{allStats?.duration_s.p10 != null && allStats.duration_s.p90 != null ? `most ${fmtSpan(allStats.duration_s.p10)} – ${fmtSpan(allStats.duration_s.p90)}` : 'no complete cycles'}</div></div>
      {/if}
      {#if phasesRes?.cycles.length && allStats}
      <div class="kpi">
        <div class="label">Cycles</div><div class="value">{phasesRes.cycles.length}</div>
        <div class="sub">{#if wakeTypes.length}{wakeTypes.map((v) => `${v.instances.length} ${v.name}`).join(' · ')}{:else}{allStats.usable} complete · {fmtSpan(allStats.duration_s.mean ?? 0)}{cur ? ` · ${fmtCharge(allStats.charge_c.mean)}` : ''} each{/if}</div>
        {#if wokenBy.length}<div class="sub" title="What woke the board, from its log (phase profile: wake reason line)">woken by: {wokenBy.map(([r, n]) => `${n} ${r}`).join(' · ')}</div>{/if}
      </div>
      {:else if cur}
      <div class="kpi">
        <div class="label">Wakes</div><div class="value">{wakes.length}</div>
        <div class="sub">{total?.wakes.avg_duration_s ? `${total.wakes.avg_duration_s.toFixed(1)} s · ${fmtCharge(total.wakes.avg_charge_c)} each · ${((total.wakes.charge_share ?? 0) * 100).toFixed(0)} % of charge` : 'current above the wake threshold'}</div>
      </div>
      {/if}
      {#if cur}<div class="kpi">
        <div class="label">Battery{s.battery ? ` (${s.battery.capacity_mah} mAh)` : ''}</div>
        <div class="value">{fmtLife(batteryHours(s.battery, avg))}</div>
        <div class="sub">{#if !s.battery && s.project_id != null}<a href={tabHref(s.project_id, 'hardware', s.revision_id)}>Set a battery</a>{:else}<span title={s.battery ? batteryText(s.battery) : undefined}>at the session average</span>{/if}</div>
      </div>{/if}
      {#if flashes.length}
        {@const lastFlash = flashes[flashes.length - 1]}
        <div class="kpi"><div class="label">Firmware</div>
          <button type="button" class="flashkpi" title="Show the last flash" onclick={() => showEvent(lastFlash)}>
            <span class="value flash">flashed {flashes.length}×</span>
            <span class="sub">last: {str(lastFlash.data.version) || '?'} · {str(lastFlash.data.git)} at {fmtSessionTime(lastFlash.t, duration)}</span>
          </button>
        </div>
      {/if}
      <div class="kpi"><div class="label">Data</div><div class="value">{gapCount} {gapCount === 1 ? 'gap' : 'gaps'}</div>
        {#if resets.count}
          <button type="button" class="resets" title="Unexpected resets of the board (not deep-sleep wakes or power-ons by the tracker). Click: show the first one."
            onclick={() => showReset(resets.groups.reduce((a, g) => Math.min(a, g.first_t), Infinity))}>
            <span class="value bad">{resets.count} {resets.count === 1 ? 'reset' : 'resets'}</span>
            <span class="sub bad">{resets.groups.slice(0, 3).map(resetText).join(' · ')}{resets.groups.length > 3 ? ` · +${resets.groups.length - 3} more` : ''}</span>
          </button>
        {/if}
        <div class="sub">{rawText ? `${rawText} · ` : ''}{mainLines} log lines</div>
        {#if s.modules?.analyzer}{@const u = s.modules.analyzer}<div class="sub">bus: {u.messages} messages{u.windows || u.missed ? ` · ${u.windows} stretches decoded${u.missed ? `, ${u.missed} missed` : ''}` : ''}</div>{/if}</div>
    </section>

    <section class="panel overview" aria-label="Whole session">
      <div class="ovhead">
        <h2>Whole session</h2>
        <span class="faint">drag to zoom</span>
        <span class="spacer"></span>
        {#if cycles.length}
          <label class="check small" title={overviewCrowded ? `${cycles.length} cycles: too many to see at this size, so it starts off` : ''}>
            <input type="checkbox" checked={showOverviewPhases} onchange={(e) => (overviewPhases = (e.target as HTMLInputElement).checked)} />phases{overviewCrowded ? ' (crowded)' : ''}
          </label>
        {/if}
      </div>
      {#if cur}<CurrentChart x={ox} mn={omn} mx={omx} avg={oavg} version={oversion} log={true} peaks selection={wholeView ? null : view} highlights={flashHighlights}
        onselect={(r) => setView(r)} height={110} xLabel={(v) => fmtSessionTime(v, duration)} label="Peak current over the whole session"
        bands={overviewBands} bandStyle="ticks" alerts={resetTimes} />
      {:else}<TimelineStrip rows={[{ label: 'phases', spans: overviewBands }]} view={{ a: 0, b: Math.max(duration, 0.001) }} selection={wholeView ? null : view}
        highlights={flashHighlights} alerts={resetTimes} onselect={(r) => setView(r)} xLabel={(v) => fmtSessionTime(v, duration)} label="Phases over the whole session" />{/if}
    </section>

    <div class="body">
      <div class="left">
      <section class="panel main" aria-label={cur ? 'Current' : 'Timeline'}>
        <!-- Row 1: what range you're looking at — by time, or by cycle -->
        <div class="panel-head">
          {#if cycles.length}
            <div class="seg" role="group" aria-label="Navigate by">
              <button type="button" aria-pressed={rangeMode === 'time'} onclick={() => setRangeMode('time')}>Time</button>
              <button type="button" aria-pressed={rangeMode === 'cycle'} onclick={() => setRangeMode('cycle')}>Cycles</button>
            </div>
          {/if}
          {#if rangeMode === 'cycle' && cycles.length}
            <button class="btn small ghost icon" type="button" aria-label="Previous cycle" disabled={(cycleIdx ?? 0) <= 0} onclick={() => goCycle((cycleIdx ?? 1) - 1)}>‹</button>
            <h2 class="mono">{tview?.key ? tview.name : 'Cycle'} {insts.length ? (cycleIdx ?? 0) + 1 : 0} / {insts.length}{#if cycle && !cycle.ok}<span class="warn inc" title="Incomplete cycle: it contains a gap, the board's power was switched in it, or it was cut off by the end of the session" aria-label="incomplete cycle"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M12 3l10 18H2z"></path><path d="M12 10v5M12 18v.5"></path></svg></span>{/if}
              <span class="muted">· {fmtSessionTime(view.a, span)} ({fmtSpan(span)})</span></h2>
            <button class="btn small ghost icon" type="button" aria-label="Next cycle" disabled={(cycleIdx ?? -1) >= insts.length - 1} onclick={() => goCycle((cycleIdx ?? -1) + 1)}>›</button>
            <select class="typesel" value={typeKey} onchange={(e) => { const el = e.target as HTMLSelectElement; setType(el.value); el.value = typeKey; }} aria-label="Cycle type" title="Which cycles to step through and average">
              {#each views as v (v.key)}<option value={v.key} disabled={!!v.error}>{v.name} ({v.key ? v.instances.length : usable(v).length}){v.error ? ' – needs fixing' : ''}</option>{/each}
              <option value="__edit">Edit types…</option>
            </select>
            {#if phasesThere.length > 1}
              <select class="typesel" value={onlyPhase ?? ''} onchange={(e) => { const v = (e.target as HTMLSelectElement).value; onlyPhase = v === '' ? null : Number(v); goCycle(cycleIdx ?? 0); }} aria-label="Part of the cycle" title="Show the whole cycle or one of its phases">
                <option value="">Whole cycle</option>
                {#each phasesThere as p (p.rule)}<option value={p.rule}>{p.name}</option>{/each}
              </select>
            {/if}
            {#if canAwake}
              <div class="seg" role="group" aria-label="Part of the cycle">
                <button type="button" aria-pressed={awakeOnly} onclick={() => { awakeOnly = true; goCycle(cycleIdx ?? 0); }}>Awake</button>
                <button type="button" aria-pressed={!awakeOnly} onclick={() => { awakeOnly = false; goCycle(cycleIdx ?? 0); }}>Whole</button>
              </div>
            {/if}
            <a class="btn small ghost" href={compareHref} title="Compare this cycle (A) with another one (B)">Compare…</a>
          {:else}
            <button class="btn small ghost icon" type="button" aria-label="Earlier" onclick={() => pan(-1)}>‹</button>
            <h2 class="mono">{fmtSessionTime(view.a, span)} – {fmtSessionTime(view.b, span)} <span class="muted">({fmtSpan(span)})</span></h2>
            <button class="btn small ghost icon" type="button" aria-label="Later" onclick={() => pan(1)}>›</button>
            <div class="seg" role="group" aria-label="Window size">
              {#each WINDOWS as [w, label] (w)}
                <button type="button" aria-pressed={Math.abs(span - Math.min(w, duration)) < 1e-6} disabled={w > duration * 1.5 && w !== WINDOWS[0][0]} onclick={() => setWindow(w)}>{label}</button>
              {/each}
              <button type="button" aria-pressed={wholeView} onclick={() => { zoomStack = []; setView({ a: 0, b: duration }, false); }}>All</button>
            </div>
          {/if}
          <span class="spacer"></span>
          {#if zoomStack.length}
            <button class="btn small ghost icon" type="button" title="Back to the previous range" aria-label="Back to the previous range" onclick={zoomOut}>
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M9 14L4 9l5-5"></path><path d="M4 9h11a5 5 0 010 10h-3"></path></svg>
            </button>
          {/if}
        </div>
        <!-- Row 2: how it's drawn -->
        {#if cur || cycles.length || hasLog}<div class="dispbar">
          {#if cur}<MagnifierButton />
          <div class="seg" role="group" aria-label="Scale">
            <button type="button" aria-pressed={log} onclick={() => (log = true)}>Log</button>
            <button type="button" aria-pressed={!log} onclick={() => (log = false)}>Lin</button>
          </div>{/if}
          {#if hasLog}<LogViewSwitch />{/if}
          {#if cycles.length}
            {#if cur}<div class="seg" role="group" aria-label="How to show phases">
              <button type="button" aria-pressed={phaseStyle === 'bands'} onclick={() => setPhaseStyle('bands')}>Bands</button>
              <button type="button" aria-pressed={phaseStyle === 'lines'} onclick={() => setPhaseStyle('lines')}>Lines</button>
              <button type="button" aria-pressed={phaseStyle === 'off'} onclick={() => setPhaseStyle('off')}>No phases</button>
            </div>{/if}
            <span class="legend-ph">
              {#each rules as r, i (i)}<span><i style:background={r.color}></i>{r.name}</span>{/each}
            </span>
          {/if}
        </div>{/if}
        {#if selection}
          <div class="sel-bar" aria-live="polite">
            <strong class="mono">Selection {fmtSpan(selection.b - selection.a)}</strong>
            {#if !cur}
              <span class="mono">{plural(lines.filter((l) => l.x != null && l.x >= selection!.a && l.x < selection!.b).length, 'log line')}</span>
              {#if rules.length}<span class="mono">{plural(cycles.filter((c) => c.t >= selection!.a && c.t < selection!.b).length, 'cycle start')}</span>{/if}
            {:else if selStats}
              <span class="mono">average {fmtAmps(selStats.mean_a)}</span>
              <span class="mono">charge {fmtCharge(selStats.charge_c)}</span>
              <span class="mono">peak {fmtAmps(selStats.max_a)}</span>
              <span class="mono">min {fmtAmps(selStats.min_a)}</span>
              <span class="faint">{selStats.exact ? 'exact, from raw samples' : 'from summaries'}</span>
            {:else}<span class="faint">calculating…</span>{/if}
            <span class="spacer"></span>
            <button class="btn small" type="button" onclick={() => selection && setView(selection)}>Zoom in</button>
            <button class="btn small ghost icon" type="button" aria-label="Clear selection" onclick={() => { selection = null; selStats = null; }}>×</button>
          </div>
        {/if}
        <div class="chartwrap" class:holding>
          {#if cur}<CurrentChart x={tx} mn={tmn} mx={tmx} avg={tavg} {version} {log} {markers} {gaps} alerts={resetTimes} highlights={[...flashHighlights, ...busHighlights]} {cursor} {showBand} {showAvg} {selection} bands={phaseStyle === 'off' ? [] : bands} bandStyle={phaseStyle === 'lines' ? 'lines' : 'bands'}
            onselect={select} height={420} xLabel={(v) => fmtSessionTime(v, span)} label="Current in the selected time range" onscale={(sc) => (scale = sc)}
            {gutter}
            lens={magnifier.on ? { load: loadLens, timeOf: lensTime, onmoment: (t) => (moment = t) } : null} />
          {:else}<TimelineStrip rows={stripRows} view={{ a: view.a, b: Math.max(view.b, view.a + 0.001) }} {version} {selection} onselect={select} alerts={resetTimes}
            highlights={[...flashHighlights, ...busHighlights]} {cursor} xLabel={(v) => fmtSessionTime(v, span)} label="Phases and log lines in the selected time range" onscale={(sc) => (scale = sc)} rowH={34} {gutter} />{/if}
          {#if lanes.length}<ChipLanes {lanes} {scale} windows={laneWindows} lit={busShade} onhover={(h) => (laneHover = h)} label="Chip lanes: bus messages in view" />{/if}
          {#if hasLog && logview.shown === 'rows'}
            <LogAxis logs={axisLogs} {scale} {selected} onselect={pickLine} oncontext={(l, e) => (ctx = { x: e.clientX, y: e.clientY, line: l as LiveLine })} {selection}
              timeOf={(l) => fmtSessionTime(l.x ?? 0, Math.min(span, 100))} starts={wakeStarts} wakes={wakeSpans} alerts={resetTimes} phase={startsRule}
              empty="No log lines in this part of the recording" bind:marks={rowMarks} bind:gutter />
          {/if}
        </div>
        <div class="legend" class:away={holding}>
          {#if cur}<button type="button" class="toggle" aria-pressed={showAvg} onclick={() => (showAvg = !showAvg)}><i class="sw line"></i>average</button>
          <button type="button" class="toggle" aria-pressed={showBand} onclick={() => (showBand = !showBand)}><i class="sw band"></i>min–max per pixel</button>{/if}
          {#if hasLog}<span><i class="sw tick"></i>log line</span>{/if}
          {#if gaps.length}<span><i class="sw hatch"></i>log lines missing</span>{/if}
          {#if hasBus}<label class="lanetog"><input type="checkbox" bind:checked={showLanes} onchange={() => setLanesPref(showLanes)} /> chip lanes</label>{/if}
          {#if cur && viewStats}<span class="mono">on screen: {fmtAmps(viewStats.mean_a)} · {fmtCharge(viewStats.charge_c)} · peak {fmtAmps(viewStats.max_a)}</span>{/if}
          <span class="faint">{cur ? sourceText : ''}{loading ? ' · loading…' : ''}</span>
          {#if trace?.share === 'away'}<span class="warn" title={trace.share_message}>the share can't be read now: the {archived?.only_1s === true ? '1 s' : '10 ms'} summary is shown</span>
          {:else if trace?.raw_available === false}<span class="warn">no raw data stored here (soak keeps raw only around wakes)</span>{/if}
          {#if archived?.only_1s === true}<span class="faint">· archived with its 1 s summary only</span>{/if}
          {#if linesCapped && logview.shown === 'rows'}<span class="warn">only the first {ROW_LINES} log lines: zoom in for the rest</span>{/if}
          <span class="faint">· drag to select{hasLog ? ' · click a log line for the cursor · right-click it to start a phase' : ''}</span>
        </div>
      </section>
      {#if frame.phone}{@render logList()}{/if}
      {#each wireWarnings as w (w)}<p class="wirewarn" role="note">{w}</p>{/each}
      {#if hasBus}<BusPanel source={busSource} />{/if}
      {#if phasesRes?.profile && tview}
        <PhaseTable charged={cur} result={phasesRes} view={tview} current={cycle} mode={phaseMode} onmode={(m) => (phaseMode = m)} sid={id}
          ongo={(i) => { if (rangeMode !== 'cycle') setRangeMode('cycle'); goCycle(i); document.querySelector('.panel.main')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }} />
      {/if}
      </div>

      <aside class="side">
        {#if logview.shown === 'list' && !frame.phone}{@render logList()}{/if}

        <section class="panel events" aria-label="Events">
          <div class="panel-head">
            <h2>Events</h2>
            {#if cur}<div class="seg" role="group" aria-label="Event type">
              <button type="button" aria-pressed={eventTab === 'wake'} onclick={() => (eventTab = 'wake')}>Wakes ({wakes.length})</button>
              <button type="button" aria-pressed={eventTab === 'other'} onclick={() => (eventTab = 'other')}>Other ({otherRows.length}){#if resets.count}<span class="bad"> ⚠</span>{/if}</button>
            </div>{/if}
            <span class="spacer"></span>
            {#if shownEvents === 'wake'}
              <button class="btn small ghost icon" type="button" aria-label="Previous wake" onclick={() => stepWake(-1)}>‹</button>
              <button class="btn small ghost icon" type="button" aria-label="Next wake" onclick={() => stepWake(1)}>›</button>
            {/if}
          </div>
          <div class="evlist mono">
            {#if shownEvents === 'wake'}
              {#each wakes as e (e.id)}
                <button type="button" class="ev" class:inview={e.t >= view.a && e.t <= view.b} onclick={() => showEvent(e)}>
                  <span class="t">{fmtSessionTime(e.t, 10)}</span>
                  <span>{fmtSpan((e.end_t ?? e.t) - e.t)}</span><span>{fmtCharge(e.charge_c)}</span><span class="muted">peak {fmtAmps(e.peak_a)}</span>
                </button>
              {:else}
                <div class="empty">No wakes detected (current never went above the wake threshold, or it never went below it).</div>
              {/each}
            {:else}
              {#each otherRows as r (r.g ? `g${r.gi}` : r.e?.id)}
                {#if r.g}
                  {@const g = r.g}
                  <button type="button" class="ev reset" class:inview={g.times.some((t) => t >= view.a && t <= view.b)} onclick={() => stepReset(r.gi)}
                    title={`${g.count}× ${g.label} (${g.chip})${g.panic ? `\n${g.panic}` : ''}${g.explanation ? `\nBefore it: ${g.explanation}` : ''}${g.count > 1 ? '\nClick again for the next one.' : ''}`}>
                    <span class="t">{fmtSessionTime(g.first_t, 10)}</span>
                    <span class="kind bad">reset</span><span class="bad">{g.label}{g.count > 1 ? ` ×${g.count}` : ''}</span><span class="muted expl">{g.panic ?? g.explanation ?? ''}</span>
                  </button>
                {:else if r.e && r.e.kind === 'flash'}
                  {@const e = r.e}
                  {@const cmp = beforeAfterHref(e)}
                  <div class="evflash" class:inview={e.t >= view.a && e.t <= view.b}>
                    <button type="button" class="ev" onclick={() => showEvent(e)} title="Show the flash">
                      <span class="t">{fmtSessionTime(e.t, 10)}</span>
                      <span class="kind flash">flash</span><span>{str(e.data.project)} {str(e.data.version)}</span><span class="muted">{str(e.data.git)}</span>
                    </button>
                    <div class="evmore">
                      <span class="muted">{e.end_t != null ? fmtSpan(e.end_t - e.t) : ''} · from {str(e.data.host) || '?'}{e.data.power_cycled ? ' · power-cycled first' : ''}{e.data.result === 'failed' ? ' · failed' : ''} · resets here are expected</span>
                      {#if cmp}<a class="btn small" href={cmp} title="The last cycle before the flash against the first one after it">Compare before / after</a>{/if}
                    </div>
                  </div>
                {:else if r.e}
                  {@const e = r.e}
                  <button type="button" class="ev" class:inview={e.t >= view.a && e.t <= view.b} onclick={() => showEvent(e)}>
                    <span class="t">{fmtSessionTime(e.t, 10)}</span>
                    <span class="kind">{e.kind.replaceAll('_', ' ')}</span><span class="muted why">{e.end_t != null ? fmtSpan(e.end_t - e.t) : ''}{e.kind === 'log_gap' ? ` · ${str(e.data.label)}:` : ''} {e.data.reason ?? (e.data.skipped ? `${str(e.data.skipped)} not stored` : '')}</span>
                  </button>
                {/if}
              {:else}
                <div class="empty">Nothing else happened.</div>
              {/each}
            {/if}
          </div>
        </section>
        {#if cur && s.config.battery}
          <BatteryPanel {id} duration={s.duration_s} battery={s.config.battery as BatteryForm} startMv={(s.config.voltage_mv as number | null) ?? null} {wakes} />
        {/if}
        {#if cur && allStats && views.length}<WhatIf result={phasesRes!} sid={id} battery={s.battery} project={s.project_id ?? null} />{/if}
      </aside>
    </div>

    {#if ctx}
      {@const c = ctx}
      <div class="ctx popover" role="menu" use:place={{ x: c.x, y: c.y }} use:outsideClose={() => (ctx = null)}>
        <button type="button" role="menuitem" disabled={!canEditRules || c.line.source !== lines[0]?.source} title={c.line.source !== lines[0]?.source ? 'Phases come from the main log' : undefined} onclick={() => { draft = ruleFromLine(c.line); rulesTab = 'phases'; rulesOpen = true; ctx = null; }}>Start a phase here…</button>
        <button type="button" role="menuitem" onclick={() => { selected = c.line; ctx = null; }}>Put the cursor here</button>
      </div>
    {/if}
    {#if rulesOpen && canEditRules}
      <RulesEditor sessionId={id} profileId={phasesRes!.profile!.id} {draft} tab={rulesTab} onclose={() => (rulesOpen = false)}
        onsaved={() => { rulesOpen = false; draft = null; void loadPhases(); }} />
    {/if}
  {:else if !error}
    <div class="faint">Loading…</div>
  {/if}
</div>

{#snippet logList()}
  <div class="logwrap" class:holding>
    <LogPanel lines={shownLines} selected={selected && selected.source === shownLines[0]?.source ? selected.seq : null} onselect={pickLine}
      oncontext={(l, e) => (ctx = { x: e.clientX, y: e.clientY, line: l })} head={logSources.length > 1 ? logTabs : undefined} near={holding ? moment : null}
      timeOf={(l) => fmtSessionTime(l.x ?? 0, 0.5)} follow={false}
      status={tab ? `${plural((otherLines[tab.id] ?? []).length, 'line')} in view` : `${listed.length}${linesCapped || listed.length < lines.length ? ` (first ${LIST_LINES}, zoom in for more)` : ''} lines in view`}
      empty={hasLog ? 'No log lines in this range' : 'This recording has no log'} alerts={tab ? [] : resetTimes} />
  </div>
{/snippet}

{#snippet logTabs()}
  <div class="seg" role="group" aria-label="Log source">
    {#each logSources as x (x.id)}
      <button type="button" aria-pressed={x.main ? !tab : tab?.id === x.id} onclick={() => (logTab = x.id)}>{x.label}</button>
    {/each}
  </div>
{/snippet}

<style>
  .typesel { min-height: 32px; border-radius: var(--r-control); border: 1px solid var(--line); background: var(--bg); color: var(--text); padding: 0 8px; font: inherit; font-size: var(--fs-body); max-width: 220px; }
  .page { max-width: 1680px; margin: 0 auto; padding: 16px 24px 28px; display: flex; flex-direction: column; gap: 16px; }
  .banner.warn { padding: 10px 14px; border-radius: var(--r-panel); border: 1px solid var(--warn); background: var(--warn-bg); }
  .banner.bad { padding: 10px 14px; border-radius: var(--r-panel); border: 1px solid var(--rec); color: var(--rec); background: var(--rec-bg); }
  .titlebar { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px; }
  .title { flex: 1 1 200px; min-width: 0; }
  h1 { margin: 0; font-size: var(--fs-title); display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .meta { font-size: var(--fs-body); color: var(--muted); margin-top: 4px; }
  .meta .board { color: var(--text); text-decoration: none; font-weight: 500; }
  .meta .board:hover { text-decoration: underline; }
  .edit { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
  .edit .input { width: auto; flex: 1 1 200px; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: var(--r-pill); font-size: var(--fs-small); font-weight: 600; }
  .badge.detail { color: var(--cat-5); background: color-mix(in srgb, var(--cat-5) 12%, transparent); }
  .badge.soak { color: var(--cat-1); background: color-mix(in srgb, var(--cat-1) 12%, transparent); }
  .badge.rec { color: var(--rec); background: var(--rec-bg); }
  .badge.warn { color: var(--warn); background: var(--warn-bg); }
  .badge.mod { color: var(--muted); background: var(--raised); font-weight: 500; }
  .badge.arch { display: inline-flex; align-items: center; gap: 4px; vertical-align: middle; color: var(--muted); background: var(--raised); font-weight: 500; }
  .archnote { margin: 0; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }
  .overview { padding: 8px 12px 6px 4px; }
  .ovhead { display: flex; align-items: center; gap: 10px; padding: 4px 10px 2px; }
  .ovhead .check { min-height: 24px; font-size: var(--fs-small); color: var(--muted); }
  .ovhead .check input { width: 15px; height: 15px; }
  .ovhead h2 { margin: 0; font-size: var(--fs-heading); font-weight: 600; }
  .ovhead span { font-size: var(--fs-small); }
  .body { display: flex; flex-wrap: wrap; gap: 16px; align-items: flex-start; }
  .left { flex: 999 1 600px; min-width: 0; display: flex; flex-direction: column; gap: 16px; }
  .main { min-width: 0; display: flex; flex-direction: column; }
  .dispbar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; padding: 8px 16px; border-bottom: 1px solid var(--line); font-size: var(--fs-body); }
  .inc { display: inline-flex; vertical-align: -1px; margin-left: 4px; }
  .small { font-size: var(--fs-small); }
  .legend-ph { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: var(--fs-small); color: var(--muted); }
  .legend-ph span { display: inline-flex; align-items: center; gap: 5px; }
  .legend-ph i { width: 10px; height: 10px; border-radius: var(--r-tag); }
  .ctx { position: fixed; z-index: 90; padding: 6px; display: flex; flex-direction: column; min-width: 220px; }
  .ctx button { text-align: left; min-height: 36px; padding: 0 10px; border: 0; border-radius: var(--r-control); background: transparent; cursor: pointer; }
  .ctx button:hover, .ctx button:focus-visible { background: var(--sel); }
  .main h2 { font-size: var(--fs-heading); }
  .sub-bar, .sel-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 16px; padding: 8px 16px; border-bottom: 1px solid var(--line); font-size: var(--fs-body); }
  .sub-bar { color: var(--muted); }
  .sel-bar { background: var(--sel); }
  .warn { color: var(--warn); }
  .wirewarn { margin: 0; padding: 10px 14px; border-radius: var(--r-panel); border: 1px solid var(--warn); background: var(--warn-bg); }
  .bad { color: var(--rec); }
  .resets { display: flex; flex-direction: column; align-items: flex-start; width: 100%; padding: 0; margin: 2px 0 0; border: 0; background: transparent; text-align: left; cursor: pointer; font: inherit; color: inherit; }
  .resets .value { margin-top: 0; }
  .resets:hover .sub { text-decoration: underline; }
  .ev.reset .expl { overflow: hidden; text-overflow: ellipsis; }
  .chartwrap { position: relative; isolation: isolate; padding: 8px 12px 0 4px; }
  /* a finger holds the chart: the closest log lines stand right under it, and the page doesn't get shorter meanwhile */
  .legend.away, .chartwrap.holding :global(.lanes .foot) { display: none; }
  .logwrap.holding { margin-bottom: 100vh; }
  .legend { display: flex; flex-wrap: wrap; gap: 6px 16px; padding: 8px 16px 12px; font-size: var(--fs-small); color: var(--muted); }
  .legend span, .toggle { display: inline-flex; align-items: center; gap: 6px; }
  .toggle { border: 1px solid var(--line); border-radius: var(--r-control); background: transparent; color: var(--muted); padding: 3px 8px; cursor: pointer; font-size: var(--fs-small); }
  .toggle[aria-pressed='false'] { opacity: 0.5; text-decoration: line-through; }
  .lanetog { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
  .lanetog input { margin: 0; accent-color: var(--accent); }
  .sw { display: inline-block; }
  .sw.line { width: 16px; height: 2px; background: var(--current); }
  .sw.band { width: 16px; height: 10px; background: var(--current-band); }
  .sw.tick { width: 1px; height: 10px; background: var(--muted); }
  .sw.hatch { width: 14px; height: 9px; background: repeating-linear-gradient(135deg, var(--rec) 0 1px, transparent 1px 5px); }
  .side { flex: 1 1 360px; min-width: 0; display: flex; flex-direction: column; gap: 16px; }
  .logwrap { display: flex; height: 460px; }
  .logwrap > :global(*) { flex: 1 1 0; }
  .events { display: flex; flex-direction: column; max-height: 360px; }
  .evlist { overflow: auto; padding: 4px 0; font-size: var(--fs-small); }
  .ev { display: grid; grid-template-columns: 84px minmax(70px, auto) minmax(60px, auto) 1fr; gap: 10px; white-space: nowrap; width: 100%; padding: 4px 14px; border: 0; background: transparent; text-align: left; cursor: pointer; font-family: var(--mono); font-size: var(--fs-small); }
  .ev .why { white-space: normal; grid-column: 3 / -1; }
  .ev:hover { background: var(--raised); }
  .ev.inview { box-shadow: inset 3px 0 0 var(--accent); }
  .ev .t { color: var(--faint); }
  .kind { font-weight: 600; }
  .kind.flash, .value.flash { color: var(--firmware); }
  .evflash { background: var(--firmware-bg); }
  .evflash.inview { box-shadow: inset 3px 0 0 var(--accent); }
  .evflash .ev:hover { background: transparent; }
  .evmore { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; padding: 0 14px 8px 108px; font-family: var(--font); font-size: var(--fs-small); }
  .flashkpi { display: flex; flex-direction: column; gap: 2px; padding: 0; border: 0; background: transparent; color: inherit; text-align: left; cursor: pointer; font: inherit; }
  @media (max-width: 720px) { .evmore { padding-left: 14px; } }
  .empty { padding: 14px; color: var(--faint); font-family: var(--font); }
  :global(.u-select) { background: var(--sel) !important; box-shadow: inset 1px 0 0 var(--accent), inset -1px 0 0 var(--accent); }
  @media (max-width: 720px) {
    .page { padding: 12px; gap: 12px; }
    .titlebar { flex-wrap: nowrap; align-items: flex-start; }
    .titlebar .nm { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); } /* it's in the top row */
    .logwrap { height: 400px; }
  }
</style>
