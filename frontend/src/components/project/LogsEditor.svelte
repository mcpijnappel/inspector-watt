<script lang="ts">
  // Hardware › Logs & buses, its editor (LogsPanel's Edit opens it): one row per serial source and bus this bench has, with its use (main log, extra
  // log, bus, off), its speed and what it's doing now, and the log speed. "Set for" picks the level: the project (what
  // every revision and controller starts from), the revision shown, or one of its controllers; below the project a
  // value is "the project's" (or the revision's) until the level sets its own. At most one main log: picking one makes
  // the old one an extra log.
  import { untrack } from 'svelte';
  import { api, type Level, type Project, type Revision, type SourceUse, type StreamLevel, type StreamSet, type StreamSource, type StreamsView, type UsbStatus } from '../../lib/api';
  import { bench } from '../../lib/bench.svelte';
  import { live } from '../../lib/live.svelte';
  import { BAUDS, LEVEL_NAMES } from '../../lib/projects';

  let { project, rev, onchange }: { project: Project; rev: Revision; onchange: () => void } = $props();

  const USE_NAMES: Record<SourceUse, string> = { main: 'Main log', extra: 'Extra log', bus: 'Bus', off: 'Off' };

  let view = $state<StreamsView | null>(null);
  let scope = $state('project'); // 'project' | 'revision' | 'c<controller id>'
  let busy = $state(false);
  let error = $state('');
  let notice = $state('');

  async function load() {
    try {
      view = await api.projectStreams(project.id, rev.id);
      error = '';
    } catch (e) {
      error = (e as Error).message;
    }
  }
  $effect(() => { void rev.id; void load(); });
  // the sources come and go (a module wired, the UART adapter plugged in): again every 15 s
  $effect(() => {
    const t = setInterval(() => { if (!busy) void load(); }, 15000);
    return () => clearInterval(t);
  });

  const keyOf = (lv: StreamLevel) => (lv.level === 'controller' ? `c${lv.id}` : lv.level);
  const levels = $derived(view?.levels ?? []);
  const lv = $derived(levels.find((l) => keyOf(l) === scope) ?? levels[0] ?? null);
  /** The level a value comes from when this one sets nothing: the project for the revision, the revision for a controller. */
  const above = $derived(!lv || lv.level === 'project' ? null : levels.find((l) => l.level === (lv.level === 'controller' ? 'revision' : 'project')) ?? null);
  const aboveName = $derived(above ? (above.level === 'project' ? "the project's" : `${above.name}'s`) : '');

  const recording = $derived(!!live.status?.session?.active);
  /** The level holds the board on the bench, so a change reaches capture now (and can't while recording). */
  const holdsBench = $derived.by(() => {
    if (!lv || bench.now?.project.id !== project.id) return false;
    if (lv.level === 'project') return true;
    if (lv.level === 'revision') return bench.now.revision.id === rev.id;
    return lv.on_bench;
  });
  const locked = $derived(recording && holdsBench);

  /** Rows: the serial sources first, the main log at the top; then the buses. */
  const rows = $derived.by(() => {
    if (!view || !lv) return [];
    const order = (s: StreamSource) => (s.kind === 'bus' ? 2 : lv.streams[s.id]?.use === 'main' ? 0 : 1);
    return [...view.sources].sort((a, b) => order(a) - order(b));
  });
  /** What the levels below the project change, for the caption. */
  const overriding = $derived(levels.filter((l) => l.level !== 'project' && (Object.keys(l.set).length || l.log_baud_set != null)).map((l) => l.name));

  // what each source is doing: lines per minute from the line counts in the live status (once a second)
  let history = $state.raw<{ t: number; lines: Record<string, number> }[]>([]);
  $effect(() => {
    const src = live.status?.sources;
    if (!src) return;
    const now = Date.now();
    const lines = Object.fromEntries(Object.entries(src).map(([k, v]) => [k, v.lines]));
    untrack(() => (history = [...history.filter((h) => now - h.t < 65000), { t: now, lines }]));
  });
  function rate(sid: string): number | null {
    const first = history[0];
    const last = history[history.length - 1];
    if (!first || !last || last.t - first.t < 5000 || first.lines[sid] == null || last.lines[sid] == null) return null;
    return ((last.lines[sid] - first.lines[sid]) / (last.t - first.t)) * 60000;
  }
  type Now = { text: string; tone: 'ok' | 'warn' | '' };
  function nowOf(s: StreamSource): Now {
    if (s.kind === 'bus') {
      const st = s.status as { health: { ok: boolean; detail: string } | null; wired: boolean } | null;
      if (!s.present) return { text: `${s.module ?? 'module'} not running`, tone: '' };
      if (!st?.wired) return { text: 'not wired', tone: '' };
      return st.health?.ok ? { text: 'decoding', tone: 'ok' } : { text: 'not streaming', tone: 'warn' };
    }
    const st = live.status?.sources[s.id] as (Record<string, unknown> & { lines: number }) | undefined;
    if (!st) {
      if (s.id === 'uart') return { text: s.present ? 'not there now' : 'not set up', tone: '' };
      return { text: s.module ? (s.present ? 'no lines yet' : `${s.module} not running`) : 'not on this bench', tone: '' };
    }
    const r = rate(s.id);
    const flow = r == null ? (st.lines ? `${st.lines} lines` : 'no lines yet') : r >= 0.5 ? `${Math.round(r)} lines/min` : 'quiet';
    const flowing = r != null && r >= 0.5;
    if (s.id === 'usb') {
      const u = st as unknown as UsbStatus;
      if (u.held) return { text: 'flashing', tone: 'warn' };
      if (!u.present) return { text: 'asleep or unplugged', tone: '' };
      if (u.wanted) return { text: u.connected ? `console open · ${flow}` : 'console opening…', tone: u.connected ? 'ok' : '' };
      if (u.use !== 'off') return { text: u.connected ? flow : 'opening…', tone: u.connected && flowing ? 'ok' : '' };
      return { text: 'console closed', tone: '' };
    }
    if (st.connected === false) return { text: 'not plugged in', tone: '' };
    return { text: flow, tone: flowing ? 'ok' : '' };
  }

  function speedWord(l: StreamLevel, sid: string): string {
    const v = l.streams[sid];
    if (!v) return '';
    if (l.baud_from[sid] === 'log') return `log speed, ${v.baud}`;
    if (v.baud) return String(v.baud);
    return v.use === 'bus' ? "the module's own" : 'log speed';
  }
  /** Where a value comes from, as a tag: only when a level sets it (the tracker's own default: no tag). */
  const tagOf = (f: Level | 'log' | 'default' | undefined) => (f === 'project' || f === 'revision' || f === 'controller' ? f : null);

  function usesFor(s: StreamSource): SourceUse[] {
    // only a module decodes a UART as a bus (a GPS on an analyzer channel)
    return s.module ? ['main', 'extra', 'bus', 'off'] : ['main', 'extra', 'off'];
  }

  async function save(streams: Record<string, StreamSet>, logBaud: number | null, before: StreamLevel) {
    if (!lv) return;
    busy = true;
    error = '';
    notice = '';
    try {
      const v = await api.setProjectStreams(project.id, { level: lv.level, id: lv.id, streams, log_baud: logBaud }, rev.id);
      const after = v.levels.find((l) => keyOf(l) === keyOf(before));
      const demoted = after ? Object.keys(before.streams).filter((sid) => before.streams[sid]?.use === 'main' && after.streams[sid]?.use === 'extra') : [];
      if (demoted.length) notice = `${demoted.map((sid) => v.sources.find((s) => s.id === sid)?.label ?? sid).join(', ')} is an extra log now: there is one main log.`;
      view = v;
      onchange();
      void live.pollStatus();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  function setUse(sid: string, value: string) {
    if (!lv) return;
    const set: Record<string, StreamSet> = Object.fromEntries(Object.entries(lv.set).map(([k, v]) => [k, { ...v }]));
    const cur = { ...(set[sid] ?? {}) };
    if (value === '') delete cur.use;
    else cur.use = value as SourceUse;
    if (value === 'main') for (const [k, v] of Object.entries(set)) if (k !== sid && v.use === 'main') v.use = 'extra';
    if (cur.use == null && cur.baud == null) delete set[sid];
    else set[sid] = cur;
    void save(set, lv.log_baud_set, lv);
  }
  function setBaud(sid: string, value: string) {
    if (!lv) return;
    const set: Record<string, StreamSet> = Object.fromEntries(Object.entries(lv.set).map(([k, v]) => [k, { ...v }]));
    const cur = { ...(set[sid] ?? {}) };
    if (value === '') delete cur.baud;
    else cur.baud = Number(value);
    // the project's entries always say their use
    if (lv.level === 'project' && cur.use == null) cur.use = lv.streams[sid]?.use ?? 'off';
    if (cur.use == null && cur.baud == null) delete set[sid];
    else set[sid] = cur;
    void save(set, lv.log_baud_set, lv);
  }
  function setLogBaud(value: string) {
    if (!lv) return;
    void save(lv.set, value === '' ? null : Number(value), lv);
  }
  const withValue = (list: number[], v: number | null | undefined) => (v == null || list.includes(v) ? list : [...list, v].sort((a, b) => a - b));
</script>

{#snippet tag(f: Level | 'log' | 'default' | undefined)}
  {@const t = tagOf(f)}
  {#if t}<span class="lvl" class:own={t !== 'project'}>{LEVEL_NAMES[t]}</span>{/if}
{/snippet}

{#if error}<div class="s-banner">{error}</div>{/if}
{#if !view || !lv}
  {#if !error}<p class="muted small">Loading…</p>{/if}
{:else}
  <div class="bar">
    <span class="muted small">Set for</span>
    <div class="seg scope" role="group" aria-label="Set for">
      {#each levels as l (keyOf(l))}
        <button type="button" aria-pressed={keyOf(l) === keyOf(lv)} onclick={() => { scope = keyOf(l); notice = ''; }}>
          {l.name}{#if l.on_bench}<span class="bench">BENCH</span>{/if}
        </button>
      {/each}
    </div>
  </div>
  <p class="small muted cap">
    {#if lv.level === 'project'}Applies to every revision and controller of {project.name}{overriding.length ? `; ${overriding.join(', ')} set${overriding.length === 1 ? 's' : ''} some of its own` : '; none overrides anything'}.
    {:else if lv.level === 'revision'}What {lv.name} sets differs from the project; its controllers start from it.
    {:else}What {lv.name} sets differs from {rev.name}; the rest comes from there.{/if}
    {#if rev.status === 'retired'}{rev.name} is retired: its boards can't go on the bench.{/if}
  </p>
  {#if locked}<div class="s-banner warn">A session is recording on {bench.now?.controller.name}: stop it to change what its logs are for.</div>{/if}
  {#if notice}<div class="s-banner info" role="status">{notice}</div>{/if}

  <section class="panel logspeed">
    <label for="log-speed" class="s-label">Log speed</label>
    <span class="row">
      <select id="log-speed" class="input sel" value={lv.log_baud_set ?? ''} disabled={busy || locked} onchange={(e) => setLogBaud((e.target as HTMLSelectElement).value)}>
        {#if lv.level !== 'project'}<option value="">{aboveName} ({above?.log_baud} baud)</option>{/if}
        {#each withValue(BAUDS, lv.log_baud_set) as b (b)}<option value={b}>{b} baud</option>{/each}
      </select>
      {@render tag(lv.log_baud_from)}
    </span>
    <span class="small muted hint">The board's log UART. The UART adapter and an analyzer channel used as a log follow it, unless their row sets its own speed.</span>
  </section>

  <section class="panel">
    <div class="s-tablewrap">
      <table class="s-table logs">
        <thead><tr><th>Stream</th><th>Comes from</th><th>Use</th><th>Speed</th><th>Now</th></tr></thead>
        <tbody>
          {#each rows as s (s.id)}
            {@const applied = lv.streams[s.id]}
            {@const now = nowOf(s)}
            <tr class:absent={!s.present}>
              <td class="name"><b>{s.label}</b><span class="mono faint id">{s.id}</span></td>
              <td class="from">{s.comes_from || '—'}</td>
              <td class="nowrap use">
                {#if s.kind === 'bus'}
                  <span class="fixed">Bus</span>
                {:else}
                  <select class="input sel" class:main={applied?.use === 'main'} aria-label="Use of {s.label}" value={lv.level === 'project' ? (applied?.use ?? 'off') : (lv.set[s.id]?.use ?? '')}
                    disabled={busy || locked} onchange={(e) => setUse(s.id, (e.target as HTMLSelectElement).value)}>
                    {#if lv.level !== 'project'}<option value="">{aboveName} ({USE_NAMES[above?.streams[s.id]?.use ?? 'off']})</option>{/if}
                    {#each usesFor(s) as u (u)}<option value={u}>{USE_NAMES[u]}</option>{/each}
                  </select>
                  {@render tag(lv.from[s.id])}
                {/if}
              </td>
              <td class="nowrap speed">
                {#if s.kind === 'bus'}<span class="faint">—</span>
                {:else if !s.speed}<span class="faint">{s.id === 'usb' ? 'native USB' : '—'}</span>
                {:else}
                  <select class="input sel" aria-label="Speed of {s.label}" value={lv.set[s.id]?.baud ?? ''} disabled={busy || locked} onchange={(e) => setBaud(s.id, (e.target as HTMLSelectElement).value)}>
                    <option value="">{lv.level === 'project' ? (applied?.use === 'bus' ? "the module's own" : `log speed (${lv.log_baud})`) : `${aboveName} (${above ? speedWord(above, s.id) : ''})`}</option>
                    {#each withValue(BAUDS, lv.set[s.id]?.baud) as b (b)}<option value={b}>{b}</option>{/each}
                  </select>
                  {@render tag(lv.baud_from[s.id])}
                {/if}
              </td>
              <td class="nowrap state"><span class="now {now.tone}">{now.text}</span></td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    <div class="s-foot"><span>Main log = phases, resets, wake reasons and the chart's markers. Extra log = stored with recordings, its own tab on Live. Bus = decoded with the sensor library (a GPS on an analyzer channel). Off = not stored; Live still shows it while it has lines. The buses (I2C, SPI) are always decoded: their wiring is in Settings → <a href="#/settings/modules">Modules</a>.</span></div>
  </section>
{/if}

<style>
  .bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .scope { flex-wrap: wrap; }
  .scope button { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
  .cap { margin: -4px 0 0; }
  .logspeed { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; padding: 12px 16px; }
  .logspeed .hint { flex: 1; min-width: min(260px, 100%); }
  .row { display: flex; align-items: center; gap: 6px; }
  select.input { min-height: 34px; }
  .sel { width: auto; min-width: 0; padding-right: 24px; }
  .sel.main { color: var(--ok); font-weight: 600; }
  .logs td { vertical-align: middle; }
  .logs td b { display: block; font-size: var(--fs-body); }
  .id { display: block; font-size: var(--fs-small); }
  .from { color: var(--muted); min-width: 140px; }
  .nowrap { white-space: nowrap; }
  .fixed { display: inline-block; padding: 4px 10px; border: 1px dashed var(--line); border-radius: var(--r-control); color: var(--muted); }
  .absent b { color: var(--muted); }
  .now { font-size: var(--fs-small); padding: 2px 7px; border-radius: var(--r-tag); background: var(--raised); color: var(--muted); white-space: nowrap; }
  .now.ok { color: var(--ok); background: var(--ok-bg); }
  .now.warn { color: var(--warn); background: var(--warn-bg); }
  .lvl { font-size: var(--fs-caption); color: var(--faint); background: var(--raised); border-radius: var(--r-tag); padding: 0 5px; margin-left: 4px; font-weight: 600; }
  .lvl.own { color: var(--accent); background: var(--sel); }
  .bench { font-size: var(--fs-caption); font-weight: 700; color: var(--ok); background: var(--ok-bg); border-radius: var(--r-tag); padding: 1px 5px; letter-spacing: 0.04em; }
  .faint { color: var(--faint); }
  .mono { font-family: var(--mono); }
  /* phones: a row per source becomes a small card (name and state, where it comes from, use and speed) */
  @media (max-width: 720px) {
    .logs thead { display: none; }
    .logs tr { display: grid; grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: 'name state' 'from from' 'use speed';
      gap: 6px 10px; padding: 10px 16px; border-top: 1px solid var(--line); }
    .logs tbody tr:first-child { border-top: 0; }
    .logs td { display: block; border: 0 !important; padding: 0 !important; min-width: 0; }
    .logs .name { grid-area: name; }
    .logs .state { grid-area: state; text-align: right; }
    .logs .from { grid-area: from; }
    .logs .use { grid-area: use; }
    .logs .speed { grid-area: speed; text-align: right; align-self: center; }
  }
  :global(.settings .s-banner.info) { border-color: var(--accent); color: var(--text); background: var(--sel); }
</style>
