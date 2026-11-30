<script lang="ts">
  // Hardware › Logs & buses: which bench input carries which stream for this revision, and where that is set (the
  // project, the revision, or a controller of its own, with reset). Edit swaps the table for the editor (LogsEditor).
  import LogsEditor from './LogsEditor.svelte';
  import { api, type Level, type Project, type Revision, type StreamLevel, type StreamSource, type StreamsView } from '../../lib/api';

  let { project, rev, onchange }: { project: Project; rev: Revision; onchange: () => void } = $props();

  let view = $state<StreamsView | null>(null);
  let editing = $state(false);
  let busy = $state(false);
  let error = $state('');

  async function load() {
    try {
      view = await api.projectStreams(project.id, rev.id);
      error = '';
    } catch (e) {
      error = (e as Error).message;
    }
  }
  $effect(() => { if (!editing) void load(); });

  const USE_NAMES = { main: 'Main log', extra: 'Extra log', bus: 'Bus', off: 'Off' } as const;
  const ORDER = { main: 0, extra: 1, bus: 2, off: 3 } as const;
  const src = (id: string): StreamSource | undefined => view?.sources.find((s) => s.id === id);
  const comes = (id: string) => {
    const s = src(id);
    return [s?.label ?? id, s?.comes_from].filter(Boolean).join(' · ');
  };
  const speed = (lv: StreamLevel, id: string) => (src(id)?.speed === false ? '–' : lv.streams[id]?.baud ? String(lv.streams[id].baud) : '–');

  type Row = { key: string; name: string; only: string; comes: string; speed: string; by: string; note: string; reset: (() => void) | null };
  const level = (l: Level) => view?.levels.find((x) => x.level === l);
  const controllers = $derived(view?.levels.filter((l) => l.level === 'controller') ?? []);
  const rows = $derived.by((): Row[] => {
    const r = level('revision');
    if (!r || !view) return [];
    const out: Row[] = [];
    // what applies to the revision: the logs and UART buses, then the buses a module decodes by itself
    const ids = Object.keys(r.streams).filter((id) => src(id)?.kind !== 'bus' && r.streams[id].use !== 'off')
      .sort((a, b) => ORDER[r.streams[a].use] - ORDER[r.streams[b].use]);
    for (const id of ids) {
      const own = !!r.set[id];
      const differs = controllers.filter((c) => c.set[id]).length;
      const follow = project.scratch ? '' : differs ? '' : own ? '(all controllers follow)' : r.from[id] === 'project' ? `(${rev.name} and all controllers follow)` : '';
      out.push({ key: `r${id}`, name: USE_NAMES[r.streams[id].use], only: '', comes: comes(id), speed: speed(r, id),
        by: own ? rev.name : r.from[id] === 'project' ? 'project' : 'default', note: follow, reset: own ? () => resetOf(r, id) : null });
    }
    for (const s of view.sources.filter((x) => x.kind === 'bus' && x.present && (x.status as { wired?: boolean } | null)?.wired !== false))
      out.push({ key: `b${s.id}`, name: 'Bus', only: '', comes: comes(s.id), speed: '–', by: 'Settings › Modules', note: '(always decoded)', reset: null });
    // what's off or only a speed on the revision itself, then each controller's own
    for (const l of [r, ...controllers]) {
      const only = l === r ? '' : `${l.name} only`;
      for (const id of Object.keys(l.set)) {
        if (l === r && ids.includes(id)) continue;
        out.push({ key: `${l.level}${l.id}${id}`, name: USE_NAMES[l.streams[id]?.use ?? 'off'], only, comes: comes(id), speed: speed(l, id),
          by: l.name, note: '', reset: () => resetOf(l, id) });
      }
      if (l.log_baud_set != null)
        out.push({ key: `${l.level}${l.id}speed`, name: 'Log speed', only, comes: "the board's log UART", speed: String(l.log_baud_set), by: l.name, note: '', reset: () => resetOf(l, null) });
    }
    return out;
  });

  /** Forget what a revision or controller sets for a source (null: its log speed): it follows the level above again. */
  async function resetOf(l: StreamLevel, id: string | null) {
    const streams = Object.fromEntries(Object.entries(l.set).filter(([k]) => k !== id));
    busy = true;
    error = '';
    try {
      view = await api.setProjectStreams(project.id, { level: l.level, id: l.id, streams, log_baud: id == null ? null : l.log_baud_set }, rev.id);
      onchange();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<section class="panel" id="logs" aria-label="Logs and buses">
  <div class="panel-head">
    <h2>Logs &amp; buses</h2>
    <span class="cap">which bench input carries which stream; read when a recording starts</span>
    <span class="spacer"></span>
    <button class="btn" type="button" onclick={() => (editing = !editing)}>{editing ? 'Done' : 'Edit'}</button>
  </div>
  {#if error}<div class="s-banner in">{error}</div>{/if}
  {#if editing}
    <div class="editor"><LogsEditor {project} {rev} {onchange} /></div>
  {:else if view}
    <div class="s-tablewrap">
      <table class="s-table">
        <thead><tr><th scope="col">Stream</th><th scope="col">Comes from</th><th scope="col">Speed</th><th scope="col">Set on</th></tr></thead>
        <tbody>
          {#each rows as r (r.key)}
            <tr>
              <td><b>{r.name}</b>{#if r.only}{' '}<span class="cap">{r.only}</span>{/if}</td>
              <td>{r.comes}</td>
              <td class="mono">{r.speed}</td>
              <td>{#if r.by === 'Settings › Modules'}<a href="#/settings/modules">{r.by}</a>{:else}{r.by}{/if}
                {#if r.note}<span class="cap">{r.note}</span>{/if}
                {#if r.reset}<button class="linkbtn" type="button" disabled={busy} onclick={r.reset} aria-label="Reset {r.name} of {r.by}: follow the level above again">reset</button>{/if}</td>
            </tr>
          {:else}
            <tr><td colspan="4" class="s-empty">Nothing is logged. Edit picks which input is the main log.</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else if !error}
    <div class="s-empty">Loading…</div>
  {/if}
</section>

<style>
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .in { margin: 12px 16px; }
  td b { font-weight: 600; white-space: nowrap; }
  .editor { padding: 12px 16px 16px; display: flex; flex-direction: column; gap: 12px; }
  .linkbtn { margin-left: 4px; }
  @media (pointer: coarse) { .linkbtn { min-height: 44px; min-width: 44px; } }
</style>
