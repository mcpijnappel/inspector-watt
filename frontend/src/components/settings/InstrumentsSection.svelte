<script lang="ts">
  // Instruments: a short list, one line each (its state, on this bench or not, the way in). The instructions are in each
  // one's guide (#/settings/instruments/<id>); "start" is "What is on your bench?".
  import FirstStart from '../instruments/FirstStart.svelte';
  import Guide from '../instruments/Guide.svelte';
  import { guideHref, setup } from '../../lib/setup.svelte';
  import SectionHead from './SectionHead.svelte';

  let { item }: { item?: string } = $props();

  $effect(() => setup.watch());
  const ACTIONS = { open: 'Open', continue: 'Continue setup', setup: 'Set up' };
</script>

{#if item === 'start'}
  <FirstStart onskip={() => (location.hash = '#/settings/instruments')} />
{:else if item && setup.byId(item)}
  {#key item}<Guide id={item} />{/key}
{:else if item && !setup.data && !setup.error}
  <p class="faint">Loading…</p>
{:else}
  <div class="s-section">
    <SectionHead title="Instruments" intro="What is on this bench. Each one has a guide, with its live state, that also helps when something is wrong." />
    {#if setup.error}<div class="s-banner">{setup.error}</div>{/if}
    {#if setup.data}
      <section class="panel list" aria-label="Instruments">
        {#each setup.data.instruments as i (i.id)}
          <div class="row">
            <strong class="name">{i.label}</strong>
            <span class="chip" title={i.error ?? undefined}><span class="dot" class:ok={i.tone === 'ok'} class:warn={i.tone === 'warn'} class:bad={i.tone === 'bad'}></span>{i.text}</span>
            <span class="tag" class:on={i.on_bench}>{i.on_bench ? 'On this bench' : 'Not on this bench'}</span>
            <a class="btn small" class:primary={i.action === 'continue'} href={guideHref(i.id)} aria-label="{ACTIONS[i.action]}: {i.label}">{ACTIONS[i.action]}</a>
          </div>
        {/each}
      </section>
      <p class="s-note"><a href={guideHref('start')}>What is on your bench?</a> asks for all of them at once. A PC that's new to this: <a href="/downloads/setup.sh" download="setup.sh">setup.sh</a> gives access to them, <a href="/downloads/compose.yaml" download="compose.yaml">compose.yaml</a> runs this version without the repository.</p>
    {:else if !setup.error}
      <p class="faint">Loading…</p>
    {/if}
  </div>
{/if}

<style>
  .list { padding: 0 16px; }
  .row { display: grid; grid-template-columns: minmax(120px, 1fr) auto auto 130px; gap: 8px 12px; align-items: center; padding: 12px 0; }
  .row + .row { border-top: 1px solid var(--line); }
  .name { font-weight: 600; min-width: 0; }
  .chip { min-height: 26px; padding: 2px 10px; white-space: normal; justify-self: end; }
  .tag { font-size: var(--fs-small); padding: 3px 10px; border-radius: var(--r-pill); background: var(--raised); color: var(--muted); white-space: nowrap; min-width: 124px; text-align: center; }
  .tag.on { background: var(--sel); color: var(--accent); }
  @media (max-width: 640px) {
    .row { grid-template-columns: minmax(0, 1fr) auto; }
    .chip { justify-self: start; grid-column: 1; }
    .name { grid-column: 1; }
    .tag { grid-column: 2; grid-row: 1; min-width: 0; }
    .row .btn { grid-column: 2; grid-row: 2; }
  }
</style>
