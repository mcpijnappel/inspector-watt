<script lang="ts">
  // Battery life per firmware version of one controller, a bar each (without a battery: the average current, where
  // shorter is better). Each version counts the session the days would come from if it were the only one. A version that didn't sleep has words instead of a bar: it doesn't compare.
  import { api, type FirmwareLife, type FirmwareLives } from '../../lib/api';
  import { ampWords, barDays, comparable, lifeWords, sleptWords } from '../../lib/days';
  import { fmtAmps, plural } from '../../lib/format';
  import { sessionHref } from '../../lib/router.svelte';

  /** cid null: nothing measured, once `state` is "known" (the overview is in). `again` changes when it has to ask again (a
   *  recording stopped, another session counts). */
  type Props = { pid: number; cid: number | null; capacity: number | null; again: unknown; state: 'loading' | 'known' | 'failed' };
  let { pid, cid, capacity, again, state: overview }: Props = $props();

  let answer = $state.raw<{ cid: number; lives: FirmwareLives } | null>(null);
  /** Only of this controller: after a switch the other one's versions are gone at once. */
  const got = $derived(answer && answer.cid === cid ? answer.lives : null);
  let error = $state('');
  let asked = 0;
  $effect(() => {
    void again;
    const mine = ++asked;
    error = '';
    if (cid == null) return;
    const of = cid;
    api.firmwareLives(pid, of, capacity).then((lives) => { if (mine === asked) answer = { cid: of, lives }; }, (e) => { if (mine === asked) error = (e as Error).message; });
  });
  const size = (v: FirmwareLife) => (capacity == null ? v.mean_a : v.days == null ? null : barDays(v.days)) ?? 0;
  const bars = $derived(comparable(got?.versions ?? []));
  const most = $derived(Math.max(1e-12, ...bars.map(size)));
  const words = (v: FirmwareLife) => (capacity == null ? ampWords(v.mean_a) : lifeWords(v.days));
  const HOW = 'Let the firmware print a line like “firmware version: 1.4.2” when it starts, or flash the board from Inspector Watt.';
</script>

<section aria-label="Firmware">
  <h2>{capacity == null ? 'Average current per firmware' : 'Battery life per firmware'}</h2>
  {#if error}<p class="error">{error}</p>
  {:else if overview === 'failed'}<p class="muted">Not loaded.</p>
  {:else if overview === 'loading' || (cid != null && !got)}<p class="muted loading">Loading…</p>
  {:else if got?.versions.length}
    <ul>
      {#each got.versions as v (v.version)}
        {@const w = words(v)}
        <li class:current={v.current}>
          <span class="fw" title={v.version}>{v.version}</span>
          <span class="bar">
            {#if bars.includes(v)}<i style:width="{(size(v) / most) * 100}%"></i>{/if}
            {#if v.slept === false}<span class="cap">#{v.session?.id} {sleptWords(v.sleep_wakes, v.wakes)}{v.looked ? `, like the newest ${v.looked} sessions` : ''}</span>{/if}
          </span>
          <span class="val">
            {#if v.session && v.mean_a != null}
              <a href={sessionHref({ id: v.session.id, project_id: pid })} title="#{v.session.id} {v.session.name}: {fmtAmps(v.mean_a)} average over {v.wakes ? plural(v.wakes, 'wake') : 'the whole recording'}">{w.value} <small>{w.unit}</small></a>
            {:else}<span class="cap">no complete wake</span>{/if}
            {#if v.current}<span class="sr-only">(the version above)</span>{/if}
          </span>
        </li>
      {/each}
    </ul>
    {#if got.unknown}<p class="cap">{plural(got.unknown, 'session')} without a known version</p>{/if}
  {:else}
    <p class="muted">{cid == null || !got?.unknown ? 'Compares versions once there are measured sessions.' : 'None of the sessions says which version it ran.'} {HOW}</p>
  {/if}
</section>

<style>
  section { min-width: 0; display: flex; flex-direction: column; gap: 10px; }
  h2 { margin: 0; font-family: var(--display); font-size: var(--fs-title); font-weight: 600; line-height: 1.2; }
  p { margin: 0; font-size: var(--fs-body); line-height: 1.45; }
  ul { margin: 0; padding: 0; list-style: none; display: grid; grid-template-columns: fit-content(40%) minmax(40px, 1fr) auto; gap: 10px 12px; align-items: center; }
  li { display: contents; }
  .fw { justify-self: start; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
  .bar i { display: block; height: 20px; min-width: 2px; border-radius: var(--r-tag); background: color-mix(in srgb, var(--faint) 60%, transparent); }
  .current .bar i { background: var(--text); }
  .val a { font-family: var(--display); font-size: var(--fs-title); font-weight: 600; font-variant-numeric: tabular-nums; color: var(--text); text-decoration: none; white-space: nowrap; }
  .val a:hover { text-decoration: underline; }
  small { font-size: var(--fs-small); font-weight: 500; color: var(--muted); }
  .cap { font-size: var(--fs-small); color: var(--muted); }
  /* one column: room for two versions, so what's below it doesn't move when they arrive */
  @media (max-width: 720px) { section { min-height: 115px; } }
  @media (max-width: 720px) and (pointer: coarse) { section { min-height: 147px; } }
  @media (pointer: coarse) { .val a { display: inline-flex; align-items: center; gap: 4px; min-height: 44px; } ul { row-gap: 0; } }
</style>
