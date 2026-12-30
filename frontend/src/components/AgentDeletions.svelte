<script lang="ts">
  // Under the top bar, on every page: an agent (MCP) asks to delete recorded sessions. It names each one; nothing goes
  // until you press Delete, and that yes is for this list only. Afterwards one line says what went.
  import { agents, clientName } from '../lib/agents.svelte';
  import { api, type AgentDeletion } from '../lib/api';
  import { binNote } from '../lib/backupwords';
  import { computer } from '../lib/computer.svelte';
  import { fmtBytes, fmtSpan, fmtStarted, plural } from '../lib/format';
  import { live } from '../lib/live.svelte';
  import { sessionHref } from '../lib/router.svelte';

  /** Answered here: gone from the page at once, not only after the next poll (slow while capture is away). */
  let answered = $state<number[]>([]);
  const asked = $derived((agents.state?.deletions ?? []).filter((d) => !answered.includes(d.id)));
  const now = $derived(live.status?.time ?? Date.now() / 1000);
  let busy = $state(false);
  let note = $state('');
  let error = $state('');

  const total = (d: AgentDeletion) => d.sessions.reduce((a, s) => a + s.bytes, 0);
  /** What happens to the copies on the share: each different line once. */
  const bins = (d: AgentDeletion) => [...new Set(d.sessions.map((s) => binNote(computer.now?.backup, s.scratch, s.archived)).filter((x) => x != null))];

  /** The lists too long to show at once: they say so, since every name in them goes. */
  let long = $state<Record<number, boolean>>({});
  function overflow(node: HTMLElement, id: number) {
    const ro = new ResizeObserver(() => (long[id] = node.scrollHeight > node.clientHeight + 1));
    ro.observe(node);
    return { destroy: () => ro.disconnect() };
  }

  async function answer(d: AgentDeletion, allow: boolean) {
    busy = true;
    note = error = '';
    try {
      const r = await api.agentDeletionAnswer(d.id, allow);
      answered = [...answered, d.id];
      if (allow) {
        const left = d.sessions.filter((s) => !r.deleted.some((x) => x.id === s.id));
        note = `Deleted ${plural(r.deleted.length, 'session')}, ${fmtBytes(r.freed_bytes)} of files.`
          + (left.length ? ` Not deleted: ${left.map((s) => `${s.name} (${r.refused.find((x) => x.id === s.id)?.why ?? 'unknown'})`).join(', ')}.` : '');
      }
    } catch (e) {
      error = (e as Error).message;
    }
    busy = false;
    void agents.poll();
  }
</script>

{#each asked as d (d.id)}
  {@const left = Math.max(0, Math.round((d.expires_at ?? now) - now))}
  <div class="banner" role="alertdialog" aria-label="Agent asks to delete sessions">
    <svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"></path></svg>
    <div class="what">
      <span class="t">{clientName(d.client)} {d.via === 'lan' ? `on ${d.host}` : 'on this machine'} asks to delete {plural(d.sessions.length, 'session')} for good · {fmtBytes(total(d))}</span>
      <ul use:overflow={d.id} class:long={long[d.id]}>
        {#each d.sessions as s (s.id)}
          <li><a href={sessionHref({ id: s.id, project_id: s.project_id })}>{s.name}</a>
            <span class="muted small">#{s.id} · {[s.project, fmtStarted(s.started_at), fmtSpan(s.duration_s ?? 0), s.archived ? 'archived on the share' : fmtBytes(s.bytes), s.kept ? 'pinned: keep on this computer' : null].filter(Boolean).join(' · ')}</span></li>
        {/each}
      </ul>
      {#if long[d.id]}<span class="muted small">Scroll the list to see all {d.sessions.length}.</span>{/if}
      {#if d.refused.length}<span class="muted small">Asked for too, but stays: {d.refused.map((r) => `${r.name ?? `#${r.id}`} (${r.why})`).join(', ')}</span>{/if}
      {#each bins(d) as b (b)}<span class="muted small">{b}</span>{/each}
    </div>
    <div class="acts">
      <button class="btn small danger" type="button" disabled={busy} onclick={() => answer(d, true)}>Delete {plural(d.sessions.length, 'session')}</button>
      <button class="btn small ghost" type="button" disabled={busy} onclick={() => answer(d, false)}>Keep {d.sessions.length === 1 ? 'it' : 'them'}</button>
      <span class="faint small">Waits {Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')} more, then nothing is deleted.</span>
    </div>
  </div>
{/each}
{#if note || error}
  <div class="banner done" role="status">
    <span class:error>{error || note}</span>
    <button class="btn small ghost" type="button" onclick={() => (note = error = '')}>Close</button>
  </div>
{/if}

<style>
  .banner { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 8px 14px; padding: 10px 24px; border-bottom: 1px solid var(--line); font-size: var(--fs-body); background: var(--warn-bg); }
  .banner.done { align-items: center; background: var(--panel); }
  .ic { flex: 0 0 auto; margin-top: 2px; color: var(--warn); }
  .what { flex: 1 1 260px; display: flex; flex-direction: column; gap: 4px; min-width: 0; overflow-wrap: anywhere; }
  .t { font-weight: 600; }
  ul { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 4px; max-height: 30vh; overflow-y: auto; }
  ul.long { padding: 6px 10px; border: 1px solid var(--line); border-radius: var(--r-control); background: var(--panel); }
  li a { color: var(--text); font-weight: 500; }
  .acts { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .small { font-size: var(--fs-small); }
  .btn.danger { background: var(--rec-strong); border-color: var(--rec-strong); color: #fff; }
  @media (max-width: 720px) { .banner { padding: 10px 12px; } }
</style>
