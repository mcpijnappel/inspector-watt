<script lang="ts">
  // The Overview's Setup panel (#104): while a step of the revision's setup is open, what is missing and what you lose
  // by it, each with a link into that step of the guide; skipped steps in grey. Hide folds it to one line (saved on the
  // revision); it's gone by itself when nothing is open. Not in Scratch.
  import { api, type Guide, type Project, type Revision } from '../../lib/api';
  import { STEP_TITLES } from '../../lib/guidewords';
  import { setupHref } from '../../lib/router.svelte';

  let { project, rev }: { project: Project; rev: Revision } = $props();

  let guide = $state<Guide | null>(null);
  let busy = $state(false);
  let error = $state('');
  $effect(() => {
    void project;
    api.guide(rev.id).then((g) => { guide = g; error = ''; }).catch((e) => (error = (e as Error).message));
  });

  async function hide(hidden: boolean) {
    busy = true;
    try {
      guide = await api.setGuide(rev.id, { hidden });
      error = '';
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  const lines = $derived(guide?.steps.filter((s) => s.state !== 'done') ?? []);
  const n = $derived(guide?.open ?? 0);
  const things = $derived(`${n} thing${n === 1 ? '' : 's'} open`);
</script>

{#if error}
  <div class="s-banner">{error}</div>
{:else if guide && n > 0}
  {#if guide.hidden}
    <section class="panel line" aria-label="Setup of {rev.name}">
      <span class="ic" aria-hidden="true">!</span>
      <span class="txt">Setup of {rev.name}: {things}</span>
      <button class="btn small ghost" type="button" disabled={busy} onclick={() => hide(false)}>Show</button>
    </section>
  {:else}
    <section class="panel" aria-label="Setup of {rev.name}">
      <div class="panel-head">
        <h2>Setup of {rev.name}</h2>
        {#if guide.total}<span class="cap">{guide.done} of {guide.total}</span>{/if}
        <span class="spacer"></span>
        <a class="btn" href={setupHref(project.id, rev.id)}>{guide.done > 1 || guide.asked && guide.kind === 'revision' ? 'Continue setup' : 'Set up'}</a>
        <button class="btn ghost" type="button" disabled={busy} onclick={() => hide(true)}>Hide</button>
      </div>
      <ul class="list">
        {#if !guide.asked}
          <li class="miss"><span class="ic" aria-hidden="true">!</span><span class="what">Say what changed since the revision before</span><a href={setupHref(project.id, rev.id, 'changes')}>What changed?</a></li>
        {/if}
        {#each lines as s (s.id)}
          <li class:miss={s.state === 'open'} class:skip={s.state === 'skipped'}>
            <span class="ic" aria-hidden="true">{s.state === 'open' ? '!' : '–'}</span>
            <span class="what">{#if s.state === 'skipped'}{STEP_TITLES[s.id]}: skipped{:else}{s.missing ?? `${STEP_TITLES[s.id]}: not done`}{/if}</span>
            <a href={setupHref(project.id, rev.id, s.id)}>{STEP_TITLES[s.id]}</a>
          </li>
        {/each}
      </ul>
    </section>
  {/if}
{/if}

<style>
  .cap { font-size: var(--fs-small); color: var(--muted); }
  .list { list-style: none; margin: 0; padding: 0; font-size: var(--fs-body); }
  .list li { display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; gap: 4px 10px; align-items: baseline; padding: 8px 16px; }
  .list li + li { border-top: 1px solid var(--line); }
  .ic { text-align: center; font-weight: 600; }
  .miss .ic { color: var(--warn); }
  .skip, .skip .ic { color: var(--faint); }
  .what { overflow-wrap: anywhere; }
  .list a { white-space: nowrap; }
  .line { display: flex; align-items: center; gap: 10px; padding: 6px 8px 6px 16px; font-size: var(--fs-body); }
  .line .ic { color: var(--warn); }
  .line .txt { flex: 1; min-width: 0; }
  @media (max-width: 480px) {
    .list li { grid-template-columns: 16px minmax(0, 1fr); }
    .list a { grid-column: 2; }
  }
</style>
