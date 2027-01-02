<script lang="ts">
  import ImportSession from '../components/ImportSession.svelte';
  import Sparkline from '../components/Sparkline.svelte';
  import { api, moduleBadges, type SessionSummary } from '../lib/api';
  import { archive } from '../lib/archive.svelte';
  import { archiveLabel, archivedOf, gb, inPlace, isKept, whyNot, type Place } from '../lib/archivewords';
  import { binNote } from '../lib/backupwords';
  import { WHILE_RECORDING } from '../lib/bundlewords';
  import { computer } from '../lib/computer.svelte';
  import { scratchProject } from '../lib/scratch.svelte';
  import { findingText } from '../lib/findings';
  import { fwText, sessionFirmware } from '../lib/firmware';
  import { fmtAmps, fmtBytes, fmtCharge, fmtSpan, fmtStarted } from '../lib/format';
  import { live } from '../lib/live.svelte';
  import { hasCurrent } from '../lib/signals';
  import { sessionList } from '../lib/sessionlist.svelte';
  import { compareHref, findingHref, router, sessionHref } from '../lib/router.svelte';

  const sessions = $derived(sessionList.all);
  const loaded = $derived(sessionList.loaded);
  let error = $state('');
  let query = $state('');
  let kind = $state<'all' | 'detail' | 'soak'>('all');
  let place = $state<Place>('all');
  /** The project's sessions (the Sessions tab), with revision and controller filters (?rev=, ?controller=). */
  let { projectId }: { projectId: number } = $props();
  let revision = $state<number | 'all'>(Number(router.route.query.get('rev')) || 'all');
  let controller = $state<number | 'all'>(Number(router.route.query.get('controller')) || 'all');
  const mine = $derived(sessions.filter((s) => s.project_id === projectId));
  /** The revisions and controllers this project's sessions ran on (also ones deleted since: their sessions keep the name). */
  const revisions = $derived.by(() => {
    const seen = new Map<number, string>();
    for (const s of mine) if (s.revision_id != null && !seen.has(s.revision_id)) seen.set(s.revision_id, s.revision_name ?? `#${s.revision_id}`);
    return [...seen].map(([id, label]) => ({ id, label }));
  });
  const controllers = $derived.by(() => {
    const seen = new Map<number, string>();
    for (const s of mine) if ((revision === 'all' || s.revision_id === revision) && s.controller_id != null && !seen.has(s.controller_id))
      seen.set(s.controller_id, `${s.controller_name}${revision === 'all' && s.revision_name ? ` (${s.revision_name})` : ''}`);
    return [...seen].map(([id, label]) => ({ id, label })).sort((a, b) => a.label.localeCompare(b.label));
  });
  $effect(() => { if (loaded && controller !== 'all' && !controllers.some((c) => c.id === controller)) controller = 'all'; });
  let picked = $state<number[]>([]);
  let confirmDelete = $state<number | null>(null);
  let importing = $state(false);

  const load = sessionList.load;
  $effect(() => sessionList.use(true)); // running sessions grow
  $effect(() => archive.watch(() => void load())); // an archive step finished: its mark changes

  const shown = $derived(
    mine.filter((s) => (kind === 'all' || s.kind === kind) && inPlace(s.config, place) && (revision === 'all' || s.revision_id === revision) && (controller === 'all' || s.controller_id === controller) && (!query.trim() || `${s.name} ${s.notes} ${findingText(s.finding)}`.toLowerCase().includes(query.trim().toLowerCase()))),
  );
  const totalRaw = $derived(mine.reduce((a, s) => a + (archivedOf(s.config) ? 0 : s.raw_bytes ?? 0), 0));
  const totalArchived = $derived(mine.reduce((a, s) => a + (archivedOf(s.config) ? s.raw_bytes ?? 0 : 0), 0));
  const recordingId = $derived(live.status?.session?.active ? live.status.session.session?.id : undefined);
  /** Export and import wait while any recording runs. */
  const recordingNow = $derived(!!live.status?.session?.active);

  /** Ticked sessions, oldest first: with two, the older is A and the newer B (before / after). */
  const ticked = $derived(picked.map((id) => sessions.find((s) => s.id === id)).filter((s): s is SessionSummary => !!s)
    .sort((a, b) => a.started_at.localeCompare(b.started_at)));
  /** One session: A = a typical wake of it, B = the next one (Compare picks them). Two: a typical wake of each. */
  const compareLink = $derived(ticked.length === 1 ? compareHref(`a=${ticked[0].id}`, projectId)
    : ticked.length === 2 ? compareHref(`a=${ticked[0].id}&b=${ticked[1].id}`, projectId) : undefined);
  /** The ticked ones that can be archived (the api checks the same: never running, Scratch or pinned). */
  const scratchId = $derived(scratchProject()?.id);
  const canGo = $derived(ticked.filter((s) => !whyNot(s, scratchId)));
  const archiveOn = $derived(!!archive.now?.settings.enabled);
  let archiveNote = $state('');

  function toggle(id: number) {
    picked = picked.includes(id) ? picked.filter((x) => x !== id) : [...picked, id];
  }
  const allPicked = $derived(shown.length > 0 && shown.every((s) => picked.includes(s.id)));
  function toggleAll() {
    picked = allPicked ? picked.filter((id) => !shown.some((s) => s.id === id)) : [...new Set([...picked, ...shown.map((s) => s.id)])];
  }

  async function archiveTicked() {
    archiveNote = '';
    try {
      const r = await api.archiveSessions(canGo.map((s) => s.id));
      archiveNote = `${r.queued.length} on the way to the share${r.refused.length ? `; ${r.refused.length} can't go` : ''}.`;
      picked = picked.filter((id) => !r.queued.includes(id));
      await archive.poke();
    } catch (e) {
      error = (e as Error).message;
    }
  }

  async function keep(s: SessionSummary) {
    try {
      await api.keepSession(s.id, !isKept(s.config));
      await load();
    } catch (e) {
      error = (e as Error).message;
    }
  }

  async function remove(id: number) {
    try {
      await api.deleteSession(id);
      picked = picked.filter((x) => x !== id);
      confirmDelete = null;
      await load();
    } catch (e) {
      error = (e as Error).message;
    }
  }
</script>

<div class="page">
  <div class="head">
    <h1>Sessions</h1>
    <label class="search">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><path d="M21 21l-4-4"></path></svg>
      <span class="sr-only">Search sessions</span>
      <input type="search" placeholder="Search names, notes, findings" bind:value={query} />
    </label>
    <div class="seg" role="group" aria-label="Kind">
      <button type="button" aria-pressed={kind === 'all'} onclick={() => (kind = 'all')}>All</button>
      <button type="button" aria-pressed={kind === 'detail'} onclick={() => (kind = 'detail')}>Detail</button>
      <button type="button" aria-pressed={kind === 'soak'} onclick={() => (kind = 'soak')}>Soak</button>
    </div>
    <div class="seg" role="group" aria-label="Where its full-rate files are">
      <button type="button" aria-pressed={place === 'all'} onclick={() => (place = 'all')}>All</button>
      <button type="button" aria-pressed={place === 'here'} onclick={() => (place = 'here')}>On this computer</button>
      <button type="button" aria-pressed={place === 'archived'} onclick={() => (place = 'archived')}>Archived</button>
    </div>
    {#if revisions.length > 1 || revision !== 'all'}
      <select class="devsel" bind:value={revision} aria-label="Revision">
        <option value="all">All revisions</option>
        {#each revisions as r (r.id)}<option value={r.id}>{r.label}</option>{/each}
      </select>
    {/if}
    {#if controllers.length > 1 || controller !== 'all'}
      <select class="devsel" bind:value={controller} aria-label="Controller">
        <option value="all">All controllers</option>
        {#each controllers as c (c.id)}<option value={c.id}>{c.label}</option>{/each}
      </select>
    {/if}
    <span class="spacer"></span>
    <button class="btn" type="button" aria-expanded={importing} onclick={() => (importing = !importing)}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20V9M7 14l5-5 5 5M5 4h14"></path></svg>
      Import…
    </button>
  </div>

  {#if importing}<ImportSession onclose={() => (importing = false)} ondone={() => void load()} />{/if}

  {#if error || sessionList.error}<div class="banner bad">{error || sessionList.error}</div>{/if}

  <div class="panel tablewrap">
    <table>
      <thead>
        <tr>
          <th scope="col" class="sel"><input type="checkbox" checked={allPicked} disabled={!shown.length} onchange={toggleAll} aria-label="Select all shown" /></th>
          <th scope="col">Session</th>
          <th scope="col">Board, firmware</th>
          <th scope="col">Recorded</th>
          <th scope="col">Started</th>
          <th scope="col" class="num">Duration</th>
          <th scope="col" class="num">Avg current</th>
          <th scope="col" class="num">Charge</th>
          <th scope="col" class="num">Wakes</th>
          <th scope="col" class="num">Raw data</th>
          <th scope="col" class="spark">Activity</th>
          <th scope="col"><span class="sr-only">Actions</span></th>
        </tr>
      </thead>
      <tbody>
        {#each shown as s (s.id)}
          {@const arch = archivedOf(s.config)}
          {@const busy = archive.pending(s.id)}
          <tr>
            <td class="sel"><input type="checkbox" checked={picked.includes(s.id)} onchange={() => toggle(s.id)} aria-label="Select {s.name}" /></td>
            <td class="what">
              <a class="name" href={sessionHref(s)}>{s.name}</a>
              {#if s.status === 'running'}<span class="badge rec">{s.id === recordingId ? 'recording' : 'running'}</span>{/if}
              {#if s.status === 'interrupted'}<span class="badge warn">interrupted</span>{/if}
              {#if arch}<span class="badge arch" title="Its full-rate files are on the share{arch.only_1s === true ? '; it kept only its 1 s summary' : ''}">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="5" rx="1"></rect><path d="M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9M10 13h4"></path></svg>archived</span>{/if}
              {#if busy}<span class="badge mod" role="status">{busy === 'fetch' ? 'fetching back…' : busy === 'step_down' ? 'dropping 10 ms…' : 'archiving…'}</span>{/if}
              {#if isKept(s.config)}<span class="badge keep" title="Keep on this computer: never archived">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 17v5M9 4h6l-1 6 3 3v2H7v-2l3-3z"></path></svg>kept here</span>{/if}
              {#each moduleBadges(s.modules) as b (b.label)}<span class="badge mod" title={b.title}>{b.label}</span>{/each}
              {#if s.notes}<div class="notes clamp" title={s.notes}>{s.notes}</div>{/if}
              {#if s.finding}{@const f = findingText(s.finding)}<a class="finding" href={findingHref(s, s.finding)} title={f}>{f}</a>{/if}
            </td>
            <td class="board">
              {#if s.controller_name || s.project_name}
                <span class="ctl">{s.controller_name ?? '–'}</span>
                <div class="notes">{s.revision_name ?? ''}</div>
              {:else}<span class="faint">–</span>{/if}
              {#if sessionFirmware(s.config)}<span class="fw">{fwText(sessionFirmware(s.config))}</span>{/if}
            </td>
            <td class="recd">{#if s.kind}<span class="badge {s.kind}">{s.kind}</span>{/if}<div>{s.recorded.join(', ') || '–'}</div></td>
            <td class="mono muted started">{fmtStarted(s.started_at)}</td>
            <td class="num mono one">{fmtSpan(s.duration_s)}</td>
            <td class="num mono strong one">{fmtAmps(s.avg_current_a)}</td>
            <td class="num mono one">{fmtCharge(s.charge_c)}</td>
            <td class="num mono">{s.cycles != null ? `${s.cycles} cycle${s.cycles === 1 ? '' : 's'}` : s.wakes ?? 0}</td>
            <td class="num mono muted">{s.raw_bytes ? (arch ? `on the share, ${fmtBytes(s.raw_bytes)}` : fmtBytes(s.raw_bytes)) : '–'}</td>
            <td class="spark">{#if hasCurrent(s)}<Sparkline id={s.id} duration={s.duration_s} label="Peak current over {s.name}" />{/if}</td>
            <td class="act">
              {#if confirmDelete === s.id}
                {@const bin = binNote(computer.now?.backup, s.project_id != null && s.project_id === scratchProject()?.id, !!archivedOf(s.config))}
                <span class="confirm">Delete for good?{#if bin}<span class="binnote">{bin}</span>{/if}
                  <button class="btn small danger" type="button" onclick={() => remove(s.id)}>Delete</button>
                  <button class="btn small ghost" type="button" onclick={() => (confirmDelete = null)}>Cancel</button>
                </span>
              {:else}
                {@const pinned = isKept(s.config)}
                <button class="btn small ghost icon" type="button" aria-pressed={pinned} disabled={!!arch}
                  title={arch ? 'Archived: Fetch back all on its page first' : pinned ? 'Kept on this computer: never archived. Click to let it go when the disk is low' : 'Keep on this computer: never archive it'}
                  aria-label="Keep {s.name} on this computer" onclick={() => keep(s)}>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill={pinned ? 'currentColor' : 'none'} stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 17v5M9 4h6l-1 6 3 3v2H7v-2l3-3z"></path></svg>
                </button>
                {#if recordingNow || s.status === 'running' || arch}
                  <button class="btn small ghost icon" type="button" disabled title={arch ? 'Its full-rate files are on the share: Fetch back all first' : WHILE_RECORDING} aria-label="Export {s.name}">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"></path></svg>
                  </button>
                {:else}
                  <a class="btn small ghost icon" href={api.exportHref(s.id)} download title="Export: download it as one .zip file" aria-label="Export {s.name}">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"></path></svg>
                  </a>
                {/if}
                <button class="btn small ghost icon" type="button" disabled={s.status === 'running'} title={s.status === 'running' ? 'Stop it first' : 'Delete'}
                  aria-label="Delete {s.name}" onclick={() => (confirmDelete = s.id)}>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"></path></svg>
                </button>
              {/if}
            </td>
          </tr>
        {:else}
          <tr><td colspan="12" class="empty">{loaded ? (mine.length ? 'No sessions match.' : 'No sessions yet. Press Record, or Save… live data.') : 'Loading…'}</td></tr>
        {/each}
      </tbody>
    </table>
  </div>
  {#if ticked.length}
    <section class="panel bar" aria-label="Picked sessions">
      <strong>{ticked.length} picked</strong>
      <span class="muted">{ticked.length === 1 ? `#${ticked[0].id} ${ticked[0].name}: compare two of its wakes with each other.`
        : ticked.length === 2 ? `A = #${ticked[0].id} ${ticked[0].name}, B = #${ticked[1].id} ${ticked[1].name}: a typical wake of each.`
        : 'Compare: pick 1 or 2.'}</span>
      <span class="spacer"></span>
      <button class="btn" type="button" onclick={() => { picked = []; archiveNote = ''; }}>Clear</button>
      {#if archiveOn}
        <button class="btn" type="button" disabled={!canGo.length} onclick={archiveTicked}
          title={canGo.length < ticked.length ? `${ticked.length - canGo.length} of them can't go: running, Scratch, pinned or archived already` : 'Their full-rate files go to the share'}>
          {canGo.length ? archiveLabel(canGo.length, canGo.reduce((a, s) => a + (s.raw_bytes ?? 0), 0)) : 'Archive'}</button>
      {:else if archive.now}
        <span class="small muted">Archive is off: <a href="#/settings/backups">Settings → Backups</a></span>
      {/if}
      {#if compareLink}<a class="btn primary" href={compareLink}>Compare selected</a>{/if}
      {#if archiveNote}<span class="small muted" role="status">{archiveNote}</span>{/if}
    </section>
  {/if}
  <div class="foot muted">{mine.length} session{mine.length === 1 ? '' : 's'} · {fmtBytes(totalRaw)} raw data{totalArchived ? ` here, ${gb(totalArchived)} archived on the share` : ''} · gaps (restarts, replugs) show as breaks in the charts</div>
</div>

<style>
  .page { max-width: 1680px; margin: 0 auto; padding: 20px 24px 28px; display: flex; flex-direction: column; gap: 16px; }
  .head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  h1 { margin: 0 8px 0 0; font-size: var(--fs-title); }
  .search { display: flex; align-items: center; gap: 6px; padding: 0 10px; min-height: 38px; border: 1px solid var(--line); border-radius: var(--r-control); color: var(--muted); background: var(--panel); }
  .search input { width: 220px; border: 0; background: transparent; outline: none; }
  .banner.bad { padding: 10px 14px; border-radius: var(--r-panel); border: 1px solid var(--rec); color: var(--rec); background: var(--rec-bg); }
  /* relative: its screen-reader texts scroll with it instead of making the page wider */
  .tablewrap { position: relative; overflow-x: auto; container-type: inline-size; }
  table { width: 100%; border-collapse: collapse; }
  /* The name gets the room that's left; the board and its firmware wrap instead of pushing the rest off the page. */
  .what { min-width: 240px; }
  th { text-align: left; font-size: var(--fs-small); font-weight: 600; color: var(--muted); padding: 12px 8px; }
  td { padding: 10px 8px; border-top: 1px solid var(--line); vertical-align: middle; font-size: var(--fs-body); }
  th:first-child, td:first-child { padding-left: 16px; }
  .num { text-align: right; }
  .strong { font-weight: 600; }
  .one { white-space: nowrap; }
  .started { min-width: 66px; }
  .sel { width: 32px; }
  .sel input { width: 18px; height: 18px; accent-color: var(--accent); }
  .spark { width: 220px; min-width: 90px; }
  @container (max-width: 1080px) { .spark { display: none; } }
  .name { font-weight: 600; color: var(--text); text-decoration: none; font-size: var(--fs-body); }
  .name:hover { text-decoration: underline; }
  .notes { font-size: var(--fs-small); color: var(--muted); margin-top: 2px; }
  .clamp { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden; }
  /* contain: a long one is cut off, and never makes the column wider */
  .finding { display: block; contain: inline-size; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-small); color: var(--text); text-decoration: none; }
  .finding:hover { text-decoration: underline; }
  .recd { font-size: var(--fs-small); color: var(--muted); }
  .recd > div { margin-top: 2px; }
  .board { min-width: 130px; max-width: 220px; }
  .board .fw { display: inline-block; margin-top: 4px; white-space: normal; }
  .board .ctl { font-weight: 500; }
  .faint { color: var(--faint); }
  .devsel { min-height: 34px; border-radius: var(--r-control); border: 1px solid var(--line); background: var(--panel); color: var(--text); padding: 0 8px; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: var(--r-pill); font-size: var(--fs-small); font-weight: 600; margin-left: 6px; }
  td > .badge { margin-left: 0; }
  .badge.detail { color: var(--cat-5); background: color-mix(in srgb, var(--cat-5) 12%, transparent); }
  .badge.soak { color: var(--cat-1); background: color-mix(in srgb, var(--cat-1) 12%, transparent); }
  .badge.rec { color: var(--rec); background: var(--rec-bg); }
  .badge.warn { color: var(--warn); background: var(--warn-bg); }
  .badge.mod { color: var(--muted); background: var(--raised); font-weight: 500; }
  .badge.arch, .badge.keep { display: inline-flex; align-items: center; gap: 4px; vertical-align: middle; color: var(--muted); font-weight: 500; }
  .badge.arch { background: var(--raised); }
  .badge.keep { border: 1px solid var(--line); padding: 1px 7px; }
  .btn.icon[aria-pressed='true'] { color: var(--accent); }
  .bar a { color: var(--accent); }
  .bar a.btn.primary { color: var(--on-accent); }
  .act { width: 1%; white-space: nowrap; text-align: right; padding-right: 16px; }
  /* Too narrow for all columns (not on phones): the rest scrolls, the buttons stay in view. */
  @container (min-width: 600px) { td.act { position: sticky; right: 0; background: var(--panel); } }
  .act .btn + .btn { margin-left: 4px; }
  .confirm { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-small); }
  :global(.btn.danger) { background: var(--rec-strong); border-color: var(--rec-strong); color: #fff; }
  .empty { text-align: center; color: var(--faint); padding: 28px; }
  .foot { font-size: var(--fs-small); }
  .bar { position: sticky; bottom: calc(var(--bottom-h) + 12px); z-index: 5; display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; padding: 12px 16px; box-shadow: var(--shadow); }
  .bar .muted { font-size: var(--fs-body); }
  .binnote { display: block; font-size: var(--fs-small); color: var(--muted); white-space: normal; max-width: 260px; }
</style>
