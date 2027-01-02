<script lang="ts">
  // What happened in a session, as a short table: how many wakes, resets, flashes and gaps. A row opens into the list of
  // its moments; click one and the chart shows it.
  import { eventWords } from '../lib/eventwords';
  import type { ResetGroup, SessionDetail, SessionEvent, SessionStats } from '../lib/api';
  import { fmtAmps, fmtCharge, plural } from '../lib/format';
  import type { Range } from '../lib/live.svelte';

  type Props = {
    s: SessionDetail;
    current: boolean;
    /** Everything but resets: those come grouped with the session. */
    events: SessionEvent[];
    /** Stretches of a log that were lost. */
    logGaps: SessionEvent[];
    total: SessionStats | null;
    view: Range;
    timeOf: (t: number) => string;
    spanOf: (d: number) => string;
    onshow: (e: SessionEvent) => void;
    /** The next (1) or previous (-1) wake from where the chart is. */
    onwake: (dir: number) => void;
    onreset: (group: number) => void;
    /** Compare the cycle before a flash with the one after it. */
    compare: (e: SessionEvent) => string | null;
  };
  let { s, current, events, logGaps, total, view, timeOf, spanOf, onshow, onwake, onreset, compare }: Props = $props();

  type Kind = 'wakes' | 'resets' | 'flashes' | 'gaps' | 'other';
  let open = $state<Kind | null>(null);

  const str = (v: unknown) => (v == null ? '' : String(v));
  const wakes = $derived(events.filter((e) => e.kind === 'wake'));
  const flashes = $derived(events.filter((e) => e.kind === 'flash'));
  const gaps = $derived([...events.filter((e) => e.kind === 'gap'), ...logGaps].sort((a, b) => a.t - b.t));
  const other = $derived(events.filter((e) => !['wake', 'reset', 'flash', 'gap', 'log_gap'].includes(e.kind)));
  const resets = $derived(s.resets);
  const lines = $derived(s.log_sources.reduce((n, x) => n + x.lines, 0));
  const nGaps = $derived((s.events.gap ?? 0) + (s.events.log_gap ?? 0));

  const rows = $derived.by((): { kind: Kind; n: number; name: string; text: string; bad?: boolean }[] => {
    const nWakes = Math.max(s.events.wake ?? 0, wakes.length);
    const w = total?.wakes;
    const lost = s.events.log_gap ?? 0;
    const log = lines ? `${plural(lines, 'log line')}, ${lost ? `lost ${lost === 1 ? 'once' : `${lost} times`}` : 'none lost'}` : 'no log';
    const last = flashes.at(-1);
    return [
      ...(current ? [{ kind: 'wakes' as const, n: nWakes, name: nWakes === 1 ? 'wake' : 'wakes', text: !nWakes ? 'current never crossed the wake threshold' : w?.avg_duration_s ? `${w.avg_duration_s.toFixed(1)} s, ${fmtCharge(w.avg_charge_c)} each` : '' }] : []),
      { kind: 'resets', n: resets.count, name: resets.count === 1 ? 'reset' : 'resets', text: resets.count ? [...new Set(resets.groups.map((g) => g.label))].join(', ') : 'no unexpected ones', bad: resets.count > 0 },
      ...(flashes.length ? [{ kind: 'flashes' as const, n: flashes.length, name: flashes.length === 1 ? 'flash' : 'flashes', text: `last: ${str(last!.data.version) || str(last!.data.git) || '?'}` }] : []),
      { kind: 'gaps', n: nGaps, name: nGaps === 1 ? 'gap' : 'gaps', text: log },
      ...(other.length ? [{ kind: 'other' as const, n: other.length, name: 'other', text: [...new Set(other.map((e) => eventWords(e.kind)))].join(', ') }] : []),
    ];
  });
  const seen = (e: SessionEvent) => e.t >= view.a && e.t <= view.b;
  const resetTitle = (g: ResetGroup) => `${g.count}× ${g.label} (${g.chip})${g.panic ? `\n${g.panic}` : ''}${g.explanation ? `\nBefore ${g.count > 1 ? 'each' : 'it'}: ${g.explanation}` : ''}${g.count > 1 ? '\nClick again for the next one.' : ''}`;
</script>

{#snippet plain(list: SessionEvent[])}
  {#each list as e (e.id)}
    <button type="button" class="ev" class:inview={seen(e)} onclick={() => onshow(e)}>
      <span class="t">{timeOf(e.t)}</span>
      <span class="kind">{eventWords(e.kind)}</span><span class="muted why">{e.end_t != null ? spanOf(e.end_t - e.t) : ''}{e.kind === 'log_gap' ? ` · ${str(e.data.label)}:` : ''} {e.data.reason ?? (e.data.skipped ? `${str(e.data.skipped)} not stored` : '')}</span>
    </button>
  {/each}
{/snippet}

<section class="panel events" aria-label="Events">
  <h2>Events</h2>
  {#each rows as r (r.kind)}
    {#snippet cells()}<b class:bad={r.bad}>{r.n} {r.name}</b><span class="muted">{r.text}</span>{/snippet}
    {#if r.n}
      <button class="sum" type="button" aria-expanded={open === r.kind} onclick={() => (open = open === r.kind ? null : r.kind)}>{@render cells()}<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg></button>
      {#if open === r.kind}
        {#if r.kind === 'wakes'}
          <div class="tools"><button class="btn small ghost" type="button" onclick={() => onwake(-1)}>‹ Previous</button><button class="btn small ghost" type="button" onclick={() => onwake(1)}>Next ›</button>
            {#if wakes.length < r.n}<span class="muted">the first {wakes.length} are listed</span>{/if}</div>
        {/if}
        <div class="evlist mono">
          {#if r.kind === 'wakes'}
            {#each wakes as e (e.id)}
              <button type="button" class="ev" class:inview={seen(e)} onclick={() => onshow(e)}>
                <span class="t">{timeOf(e.t)}</span>
                <span>{spanOf((e.end_t ?? e.t) - e.t)}</span><span>{fmtCharge(e.charge_c)}</span><span class="muted">peak {fmtAmps(e.peak_a)}</span>
              </button>
            {/each}
          {:else if r.kind === 'resets'}
            {#each resets.groups as g, gi (gi)}
              <button type="button" class="ev" class:inview={g.times.some((t) => t >= view.a && t <= view.b)} onclick={() => onreset(gi)} title={resetTitle(g)}>
                <span class="t">{timeOf(g.first_t)}</span>
                <span class="bad">{g.label}{g.count > 1 ? ` ×${g.count}` : ''}</span><span class="muted why">{g.panic ?? g.explanation ?? ''}</span>
              </button>
            {/each}
          {:else if r.kind === 'flashes'}
            {#each flashes as e (e.id)}
              {@const cmp = compare(e)}
              <div class="evflash" class:inview={seen(e)}>
                <button type="button" class="ev" onclick={() => onshow(e)} title="Show the flash">
                  <span class="t">{timeOf(e.t)}</span>
                  <span class="kind flash">{str(e.data.version) || 'flash'}</span><span class="muted why">{str(e.data.project)} {str(e.data.git)}</span>
                </button>
                <div class="evmore">
                  <span class="muted">{e.end_t != null ? spanOf(e.end_t - e.t) : ''} · from {str(e.data.host) || '?'}{e.data.power_cycled ? ' · power-cycled first' : ''}{e.data.result === 'failed' ? ' · failed' : ''} · resets here are expected</span>
                  {#if cmp}<a class="btn small" href={cmp} title="The last cycle before the flash against the first one after it">Compare before / after</a>{/if}
                </div>
              </div>
            {/each}
          {:else}{@render plain(r.kind === 'gaps' ? gaps : other)}{/if}
        </div>
      {/if}
    {:else}<div class="sum">{@render cells()}</div>{/if}
  {/each}
</section>

<style>
  .events { display: flex; flex-direction: column; padding: 12px 10px; }
  h2 { margin: 0; padding: 0 6px 4px; font-size: var(--fs-heading); font-weight: 600; }
  .sum { display: grid; grid-template-columns: 100px minmax(0, 1fr) 14px; align-items: center; gap: 10px; width: 100%; min-height: 34px; padding: 6px; border: 0; border-radius: var(--r-control); background: transparent; color: inherit; font: inherit; font-size: var(--fs-body); text-align: left; }
  .sum b { font-weight: 600; font-variant-numeric: tabular-nums; }
  .sum span { overflow-wrap: anywhere; }
  .sum svg { color: var(--muted); }
  .sum[aria-expanded='true'] svg { transform: rotate(180deg); }
  button.sum { cursor: pointer; }
  button.sum:hover { background: var(--raised); }
  .bad { color: var(--rec); }
  .tools { display: flex; align-items: center; gap: 4px; padding: 2px 0; font-size: var(--fs-small); }
  .evlist { max-height: 300px; overflow: auto; margin-bottom: 6px; font-size: var(--fs-small); }
  .ev { display: grid; grid-template-columns: 78px minmax(64px, auto) minmax(56px, auto) 1fr; gap: 10px; width: 100%; padding: 4px 6px; border: 0; background: transparent; color: inherit; text-align: left; white-space: nowrap; cursor: pointer; font-family: var(--mono); font-size: var(--fs-small); }
  .ev .why { grid-column: 3 / -1; white-space: normal; overflow-wrap: anywhere; }
  .ev:hover { background: var(--raised); }
  .inview { background: var(--sel); }
  .ev .t { color: var(--faint); }
  .kind { font-weight: 600; }
  .flash { color: var(--firmware); }
  .evflash .ev:hover { background: transparent; }
  .evmore { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; padding: 0 6px 8px; font-family: var(--font); }
  @media (pointer: coarse) { .sum, .ev { min-height: 44px; align-items: center; } }
</style>
