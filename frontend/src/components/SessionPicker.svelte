<script lang="ts">
  // Compare's session picker for A or B: this project's sessions, grouped by revision (current first, as the API lists
  // them), so two revisions can be compared. "Search this project's sessions…" at the bottom filters the list.
  import type { ProjectSummary, SessionSummary } from '../lib/api';
  import { fmtStarted } from '../lib/format';
  import { outside } from '../lib/outside';
  import { place } from '../lib/place';
  import { STATUS_NAMES } from '../lib/projects';

  let { side, sessions, project, value, onpick }: {
    /** 'A' or 'B', for the labels. */
    side: string;
    sessions: SessionSummary[];
    project: ProjectSummary | undefined;
    value: number | null;
    onpick: (sid: number) => void;
  } = $props();

  let open = $state(false);
  let searching = $state(false);
  let query = $state('');
  let list = $state<HTMLElement | null>(null);

  const picked = $derived(sessions.find((s) => s.id === value));
  const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`;

  type Group = { key: string; label: string; items: SessionSummary[] };
  const groups = $derived.by<Group[]>(() => {
    const q = query.trim().toLowerCase();
    const hits = sessions.filter((s) => !q || `#${s.id} ${s.name} ${s.notes} ${s.controller_name ?? ''}`.toLowerCase().includes(q));
    const out: Group[] = (project?.revisions ?? []).map((r) => ({ key: `r${r.id}`, label: `${r.name} · ${STATUS_NAMES[r.status]}`, items: [] }));
    const at = (key: string, label: string) => {
      let g = out.find((x) => x.key === key);
      if (!g) out.push((g = { key, label, items: [] }));
      return g;
    };
    // A revision deleted since keeps its name on its sessions.
    for (const s of hits) at(s.revision_id != null ? `r${s.revision_id}` : 'none', s.revision_id != null ? (s.revision_name ?? `#${s.revision_id}`) : 'No revision').items.push(s);
    return out.filter((g) => g.items.length);
  });

  function toggle() {
    open = !open;
    if (open) {
      searching = false;
      query = '';
      // The picked session gets focus, so the arrow keys start there.
      setTimeout(() => (list?.querySelector<HTMLElement>('[aria-selected="true"]') ?? list?.querySelector<HTMLElement>('[role="option"]'))?.focus());
    }
  }
  function pick(sid: number) {
    open = false;
    if (sid !== value) onpick(sid);
  }
  function search() {
    searching = true;
    setTimeout(() => list?.querySelector<HTMLInputElement>('input')?.focus());
  }
  /** Up and down move between the sessions (and the search field). */
  function onkey(e: KeyboardEvent) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const items = [...(list?.querySelectorAll<HTMLElement>('input, [role="option"], .find') ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    const next = items[Math.min(items.length - 1, Math.max(0, i + (e.key === 'ArrowDown' ? 1 : -1)))];
    if (next) {
      e.preventDefault();
      next.focus();
    }
  }
</script>

<div class="anchor">
  <button class="sel" type="button" aria-haspopup="listbox" aria-expanded={open} aria-label="Session {side}: {picked ? `#${picked.id} ${picked.name}` : 'none'}. Change" onclick={toggle}>
    <span class="nm">{picked ? `#${picked.id} ${picked.name}` : 'Pick a session'}</span>
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d={open ? 'M18 15l-6-6-6 6' : 'M6 9l6 6 6-6'}></path></svg>
  </button>
  {#if open}
    <!-- svelte-ignore a11y_interactive_supports_focus -->
    <div class="popover list" role="listbox" tabindex="-1" aria-label="Session {side}" bind:this={list} use:place={'left'} use:outside={() => (open = false)} onkeydown={onkey}>
      {#if searching}
        <label class="search">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="M21 21l-4-4"></path></svg>
          <span class="sr-only">Search this project's sessions</span>
          <input type="search" placeholder="Name, notes or #number" bind:value={query} />
        </label>
      {/if}
      {#each groups as g, gi (g.key)}
        {#if gi}<div class="hr"></div>{/if}
        <div class="sec" role="presentation">{g.label}</div>
        {#each g.items as s (s.id)}
          <button class="opt" type="button" role="option" aria-selected={s.id === value} onclick={() => pick(s.id)}>
            <strong>#{s.id} {s.name}</strong>
            <span class="sub">{[s.controller_name, fmtStarted(s.started_at), s.cycles != null ? plural(s.cycles, 'cycle') : plural(s.wakes ?? 0, 'wake')].filter(Boolean).join(' · ')}</span>
          </button>
        {/each}
      {:else}
        <p class="sub pad">{query.trim() ? 'No session matches.' : 'This project has no sessions yet.'}</p>
      {/each}
      {#if !searching && sessions.length > 1}
        <div class="hr"></div>
        <button class="find" type="button" onclick={search}>Search this project's sessions…</button>
      {/if}
    </div>
  {/if}
</div>

<style>
  .anchor { position: relative; min-width: 0; }
  .sel { display: flex; align-items: center; gap: 8px; min-height: 40px; max-width: 300px; padding: 0 12px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--panel); color: var(--text); font: 500 var(--fs-body) var(--font); cursor: pointer; }
  .sel[aria-expanded='true'] { border-color: var(--accent); box-shadow: 0 0 0 3px var(--sel); }
  .sel svg { flex: none; }
  .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .list { left: 0; top: calc(100% + 6px); width: 360px; max-width: calc(100vw - 24px); max-height: min(70vh, 560px); overflow-y: auto; padding: 6px 0; display: flex; flex-direction: column; }
  .sec { padding: 10px 14px 4px; font-size: var(--fs-caption); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); }
  .opt { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; min-height: 44px; padding: 8px 14px; border: 0; background: none; color: var(--text); font: inherit; text-align: left; cursor: pointer; box-sizing: border-box; }
  .opt:hover { background: var(--raised); }
  .opt[aria-selected='true'] { background: var(--sel); }
  .opt strong { font-weight: 600; font-size: var(--fs-body); max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sub { font-size: var(--fs-small); color: var(--muted); }
  .find { min-height: 44px; padding: 8px 14px; border: 0; background: none; color: var(--accent); font: 500 var(--fs-body) var(--font); text-align: left; cursor: pointer; }
  .find:hover { background: var(--raised); }
  .search { display: flex; align-items: center; gap: 6px; margin: 4px 10px 6px; padding: 0 10px; min-height: 40px; border: 1px solid var(--line); border-radius: var(--r-control); color: var(--muted); background: var(--bg); }
  .search input { flex: 1; min-width: 0; border: 0; background: transparent; outline: none; color: var(--text); }
  .hr { height: 1px; background: var(--line); margin: 6px 0; }
  .pad { margin: 0; padding: 8px 14px; }
  @media (max-width: 720px) {
    .sel { max-width: 200px; }
    .list { width: calc(100vw - 24px); }
  }
</style>
