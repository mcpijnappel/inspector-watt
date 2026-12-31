<script lang="ts">
  // The project's sessions next to the open one: search, and per session its name, state, average current and line. The
  // Sessions page has the rest (filters, compare, archive, import). It stays where you scrolled it, also when you come
  // back from another page; the open session is brought into view only when it's out of it.
  import { tick, untrack } from 'svelte';
  import { fmtAmps, fmtSpan } from '../../lib/format';
  import { found, stateOf, step } from '../../lib/frame';
  import { frame } from '../../lib/frame.svelte';
  import { live } from '../../lib/live.svelte';
  import { router, sessionHref } from '../../lib/router.svelte';
  import { sessionList } from '../../lib/sessionlist.svelte';
  import { hasCurrent } from '../../lib/signals';
  import Sparkline from '../Sparkline.svelte';

  $effect(() => sessionList.use());

  let query = $state('');
  let box = $state<HTMLElement>();
  const pid = $derived(router.projectId);
  const mine = $derived(found(sessionList.all, pid));
  const shown = $derived(query.trim() ? found(mine, pid, query) : mine);
  const openId = $derived(router.route.name === 'session' ? router.route.session : null);
  const recordingId = $derived(live.status?.session?.active ? live.status.session.session?.id : undefined);

  // Once the list is there: back to where it was. Then, and for every session opened after that, into view if it isn't.
  let placed = false;
  const ready = $derived(mine.length > 0);
  $effect(() => {
    const id = openId;
    if (!ready || !box) return;
    const el = box;
    void tick().then(() => {
      if (!placed) el.scrollTop = frame.scrolled.get(untrack(() => pid)) ?? 0;
      placed = true;
      const row = el.querySelector<HTMLElement>(`[data-id="${id}"]`);
      if (!row) return;
      const [r, b] = [row.getBoundingClientRect(), el.getBoundingClientRect()];
      if (r.top < b.top) el.scrollTop += r.top - b.top;
      else if (r.bottom > b.bottom) el.scrollTop += r.bottom - b.bottom;
    });
  });

  function onkeydown(e: KeyboardEvent) {
    const rows = [...(box?.querySelectorAll<HTMLElement>('a') ?? [])];
    const to = step(e.key, rows.indexOf(document.activeElement as HTMLElement), rows.length);
    if (to == null) return;
    e.preventDefault();
    rows[to].focus();
  }
</script>

<label class="search">
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="M21 21l-4-4"></path></svg>
  <span class="sr-only">Search this project's sessions</span>
  <input type="search" placeholder={mine.length ? `Search ${mine.length} session${mine.length === 1 ? '' : 's'}` : 'Search sessions'} bind:value={query} />
</label>
<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<nav aria-label="Sessions" bind:this={box} {onkeydown} onscroll={() => { if (placed && box) frame.scrolled.set(pid, box.scrollTop); }}>
  <ul>
    {#each shown as s (s.id)}
      {@const st = stateOf(s, recordingId)}
      <li>
        <a href={sessionHref(s)} data-id={s.id} aria-current={s.id === openId ? 'page' : undefined} title="#{s.id} {s.name}{s.notes ? `\n${s.notes}` : ''}">
          <span class="top"><b>{s.name}</b>
            {#if st}<span class="st {st.tone}">
              {#if st.tone === 'rec'}<span class="dot rec"></span>
              {:else}<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{#if st.tone === 'warn'}<path d="M12 3L2 20h20zM12 10v4M12 17v.01"></path>{:else}<path d="M3 5h18v4H3zM5 9v11h14V9M10 13h4"></path>{/if}</svg>{/if}{st.word}</span>{/if}</span>
          <span class="low">
            {#if hasCurrent(s)}<span class="mono">{fmtAmps(s.avg_current_a)}</span><span class="line" aria-hidden="true"><Sparkline id={s.id} duration={s.duration_s} label="" /></span>
            {:else}<span class="mono">{fmtSpan(s.duration_s)}</span><span class="none">without current</span>{/if}
          </span>
        </a>
      </li>
    {:else}
      <li class="empty" role="status">{sessionList.error || (!sessionList.loaded ? 'Loading…' : query.trim() ? 'No session matches.' : 'No sessions yet.')}</li>
    {/each}
  </ul>
</nav>

<style>
  .search { flex: none; display: flex; align-items: center; gap: 8px; margin: 0 14px 12px; padding: 0 10px; min-height: 36px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--bg); color: var(--faint); }
  .search:focus-within { outline: 2px solid var(--accent); outline-offset: 1px; }
  .search input { flex: 1; min-width: 0; border: 0; background: transparent; outline: none; color: var(--text); }
  nav { flex: 1 1 0; min-height: 0; overflow-y: auto; overscroll-behavior: contain; border-top: 1px solid var(--line); scrollbar-width: thin; scrollbar-color: var(--line) transparent; }
  ul { list-style: none; margin: 0; padding: 0; }
  li { border-bottom: 1px solid var(--line); }
  a { display: flex; flex-direction: column; gap: 6px; padding: 11px 14px; color: var(--text); text-decoration: none; }
  a:hover { background: var(--raised); }
  a[aria-current='page'] { background: var(--sel); }
  a:focus-visible { outline-offset: -2px; }
  .top { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 8px; }
  b { min-width: 0; font-weight: 600; overflow-wrap: anywhere; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden; }
  .st { display: inline-flex; align-items: center; gap: 5px; font-size: var(--fs-small); font-weight: 600; white-space: nowrap; color: var(--muted); }
  .st.rec { color: var(--rec); }
  .st.warn { color: var(--warn); }
  .low { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 24px; font-size: var(--fs-small); }
  .low .mono { font-weight: 600; white-space: nowrap; }
  .line { flex: 0 0 108px; }
  .line :global(svg) { height: 24px; }
  .none { color: var(--faint); }
  .empty { padding: 14px; color: var(--muted); }
</style>
