<script lang="ts">
  // The Overview's headline for one controller: the days on a charge in large type (without a battery: the average
  // current), what they come from, and another session to count on.
  import { api, type Overview, type OverviewRow, type SessionSummary } from '../../lib/api';
  import { ampWords, awakeNote, dayWords, lifeWords, newerWords } from '../../lib/days';
  import { fmtAmps, fmtSpan, fmtStarted, plural } from '../../lib/format';
  import { outside } from '../../lib/outside';
  import { place } from '../../lib/place';
  import { sessionHref } from '../../lib/router.svelte';

  type Props = { pid: number; ov: Overview; row: OverviewRow; option: number; sessions: SessionSummary[]; onpinned: () => void };
  let { pid, ov, row, option, sessions, onpinned }: Props = $props();

  const s = $derived(row.session!);
  const awake = $derived(awakeNote(s));
  const opt = $derived(s.options[option]);
  const mean = $derived(opt?.mean_a ?? s.avg_a);
  const days = $derived(ov.capacity_mah == null ? null : (opt?.days ?? s.battery_days));
  const head = $derived(ov.capacity_mah == null ? ampWords(mean) : lifeWords(days));

  /** Finished sessions of this controller with a current: the ones it can count on. */
  const choices = $derived(sessions.filter((x) => x.controller_id === row.id && x.charge_c != null && x.status !== 'running').sort((a, b) => b.id - a.id));
  let open = $state(false);
  let busy = $state(false);
  let error = $state('');
  let button = $state<HTMLButtonElement>();

  async function pick(id: number | null) {
    busy = true;
    try {
      await api.setDaysSession(pid, row.id, id);
      error = '';
      open = false;
      onpinned();
      button?.focus();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
</script>

<div class="days">
  <p class="figure"><span class="n" class:long={head.value.length > 3}>{head.value}</span> <span class="lead">{head.unit} {ov.capacity_mah == null ? 'on average' : 'on a charge'}</span></p>
  <p class="from">
    {#if ov.capacity_mah != null}{+ov.capacity_mah} mAh at {fmtAmps(mean)} average,{' '}{/if}{option > 0 ? 'worked out from' : `${ov.capacity_mah == null ? 'Measured' : 'measured'} ${dayWords(s.started_at)} in`}
    <a href={sessionHref({ id: s.id, project_id: pid })} title={s.name}>#{s.id}</a>{s.how === 'whole' ? ', over the whole recording' : ` (${plural(s.wakes ?? 0, 'wake').replace(' ', '\u00a0')})`}
  </p>
  {#if awake}<p class="note awake">{awake}</p>{/if}
  {#if s.looked}<p class="note">None of the newest {s.looked} sessions has sleep in it. Older ones weren't looked through, but you can pick one.</p>{/if}
  {#if s.pinned || row.newer}
    <p class="note">
      {#if s.pinned}You picked this session.{/if}
      {#if row.newer}
        {@const link = sessionHref({ id: row.newer.id, project_id: pid })}
        <a href={link}>#{row.newer.id}</a>
        {newerWords(row.newer)}
      {/if}
    </p>
  {/if}
  {#if choices.length > 1 || s.pinned}
    <div class="anchor">
      <button class="text" type="button" bind:this={button} aria-expanded={open} onclick={() => (open = !open)}>Use another session…</button>
      {#if open}
        <div class="popover menu" use:outside={(e) => { if (e instanceof KeyboardEvent || !button?.contains(e?.target as Node)) open = false; }} use:place={'left'} role="dialog" aria-label="Session the days count on">
          {#if error}<p class="error">{error}</p>{/if}
          <button type="button" disabled={busy} aria-pressed={!s.pinned} onclick={() => pick(null)}><b>The newest one in which it woke and slept</b><span>Changes by itself after a recording</span></button>
          {#each choices as c (c.id)}
            <button type="button" disabled={busy} aria-pressed={s.pinned && c.id === s.id} onclick={() => pick(c.id)}>
              <b>#{c.id} {c.name}</b><span>{fmtStarted(c.started_at)} · {fmtSpan(c.duration_s)} · {fmtAmps(c.avg_current_a)} average</span>
            </button>
          {/each}
        </div>
      {/if}
    </div>
  {/if}
</div>

<style>
  .days { container-type: inline-size; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
  p { margin: 0; }
  .figure { font-family: var(--display); }
  .n { display: block; margin-left: -0.03em; font-size: min(var(--fs-days), 51cqi); font-weight: 700; line-height: 0.82; letter-spacing: -0.065em; font-variant-numeric: lining-nums; white-space: nowrap; }
  /* four characters, like 12.3: smaller, and as high with the space under it */
  .n.long { font-size: min(var(--fs-days), 46cqi); margin-bottom: calc(0.82 * (min(var(--fs-days), 51cqi) - min(var(--fs-days), 46cqi))); }
  .lead { display: block; margin-top: 20px; font-size: var(--fs-lead); font-weight: 600; line-height: 1.2; letter-spacing: -0.01em; }
  .from, .note { font-size: var(--fs-body); color: var(--muted); line-height: 1.45; }
  .awake { color: var(--text); font-weight: 500; }
  .from { font-size: var(--fs-heading); }
  .anchor { position: relative; align-self: flex-start; }
  .text { padding: 4px 0; border: 0; background: none; color: var(--accent); font-size: var(--fs-body); cursor: pointer; }
  .text:hover { text-decoration: underline; }
  .menu { width: 360px; max-height: 330px; overflow-y: auto; padding: 6px; display: flex; flex-direction: column; }
  .menu button { display: flex; flex: 0 0 auto; flex-direction: column; gap: 2px; padding: 8px 10px; border: 0; border-radius: var(--r-control); background: none; text-align: left; cursor: pointer; font-size: var(--fs-body); }
  .menu button:hover { background: var(--raised); }
  .menu button[aria-pressed='true'] { background: var(--sel); }
  .menu b { font-weight: 600; overflow-wrap: anywhere; }
  .menu span { font-size: var(--fs-small); color: var(--muted); }
  .menu .error { padding: 8px 10px; }
  @media (max-width: 720px) { .lead { margin-top: 12px; } }
  @media (pointer: coarse) { .text { min-height: 44px; } .menu button { min-height: 44px; } }
</style>
