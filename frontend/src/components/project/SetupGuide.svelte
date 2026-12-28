<script lang="ts">
  // The guided setup of a revision (#/p/<id>/setup?rev=<rid>, #104): its steps one by one, the look of the instrument
  // guides (instruments/Guide.svelte). Each open step holds the real panel (Controllers, Sensors, Power, Pins, Logs &
  // buses), so there is one editor per thing. A step is done from the data (api guide.py) or by Done (what a new
  // revision copied: only by Done); Skip leaves it grey. A new revision (+ New revision) first asks what changed, walks
  // through only those parts, and ends with the differences against the revision before (Done, or Delete it); what that
  // one has stays next to the steps (RevisionCard). You can leave and come back: the marks are saved.
  import BatteriesCard from './BatteriesCard.svelte';
  import BatteryPick from './BatteryPick.svelte';
  import BenchNow from './BenchNow.svelte';
  import ControllersPanel from './ControllersPanel.svelte';
  import LogsPanel from './LogsPanel.svelte';
  import PhasesStep from './PhasesStep.svelte';
  import PinsPanel from './PinsPanel.svelte';
  import PowerPanel from './PowerPanel.svelte';
  import ProjectForm from './ProjectForm.svelte';
  import RevisionCard from './RevisionCard.svelte';
  import RevisionDiff from './RevisionDiff.svelte';
  import SensorsPanel from './SensorsPanel.svelte';
  import ClipMoves from '../ClipMoves.svelte';
  import TokenRow from '../TokenRow.svelte';
  import { api, GUIDE_CHANGES, type Guide, type GuideChange, type GuideStepId, type Project, type Revision } from '../../lib/api';
  import { bench } from '../../lib/bench.svelte';
  import { CHANGE_WORDS, STEP_INTROS, STEP_TITLES } from '../../lib/guidewords';
  import { currentAfter } from '../../lib/projects';
  import { router, tabHref } from '../../lib/router.svelte';

  type Props = { project: Project; rev: Revision; onchange: (p: Project) => void; onreload: () => void };
  let { project, rev, onchange, onreload }: Props = $props();

  type Id = GuideStepId | 'changes' | 'review';
  let guide = $state<Guide | null>(null);
  let picked = $state<Id | '' | null>((router.route.query.get('step') as Id | null) ?? null); // opened by hand ('' = all closed)
  let busy = $state(false);
  let error = $state('');
  let editProject = $state(false);
  let sensorsMode = $state<'edit' | 'add' | null>(null);
  let ticks = $state<GuideChange[]>([]);
  let confirmDelete = $state(false);

  async function load() {
    try {
      guide = await api.guide(rev.id);
      error = '';
    } catch (e) {
      error = (e as Error).message;
    }
  }
  // again after every change to the project (a panel saved something)
  $effect(() => { void project; void load(); });
  // the ticks start as saved (a reload of the guide resets ones not saved yet)
  $effect(() => { ticks = [...(guide?.changes ?? [])]; });

  const isRev = $derived(guide?.kind === 'revision');
  const before = $derived([...project.revisions].filter((r) => r.id < rev.id).sort((a, b) => b.id - a.id)[0] ?? null);
  const after = $derived(currentAfter(project, rev));
  /** The steps in order: what changed and the differences around a new revision's own. */
  const ids = $derived<Id[]>(!guide ? [] : isRev ? ['changes', ...(guide.asked ? guide.steps.map((s) => s.id) : []), ...(guide.asked ? ['review' as const] : [])] : guide.steps.map((s) => s.id));
  const stepOf = (id: Id) => guide?.steps.find((s) => s.id === id) ?? null;
  const stateOf = (id: Id): 'done' | 'open' | 'skipped' => (id === 'changes' ? (guide?.asked ? 'done' : 'open') : id === 'review' ? 'open' : stepOf(id)?.state ?? 'open');
  /** The step open now: picked by hand, else the first open one (a new revision ends on its differences). */
  const open = $derived<Id | ''>(picked ?? ids.find((id) => id !== 'review' && stateOf(id) === 'open') ?? (isRev && guide?.asked ? 'review' : ''));
  const finished = $derived(!!guide && guide.asked && guide.open === 0);
  const skipped = $derived(guide?.steps.filter((s) => s.state === 'skipped').length ?? 0);
  const titleOf = (id: Id) => (id === 'changes' ? `What changed since ${before?.name ?? 'the revision before'}?` : id === 'review' ? `Differences with ${before?.name ?? 'the revision before'}` : STEP_TITLES[id]);

  function next(after: Id, g: Guide | null = guide) {
    if (!g) return;
    const st = (id: Id) => (id === 'changes' ? 'done' : id === 'review' ? 'open' : g.steps.find((s) => s.id === id)?.state ?? 'open');
    const order: Id[] = isRev ? ['changes', ...g.steps.map((s) => s.id), 'review'] : g.steps.map((s) => s.id);
    const at = order.indexOf(after);
    const later = order.slice(at + 1).find((id) => id === 'review' || st(id) === 'open');
    picked = later ?? order.find((id) => id !== 'review' && st(id) === 'open') ?? (isRev ? 'review' : '');
    editProject = false;
    requestAnimationFrame(() => document.getElementById(`step-${picked}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }
  async function mark(id: GuideStepId, m: 'done' | 'skipped' | null) {
    busy = true;
    error = '';
    try {
      const g = await api.setGuide(rev.id, { marks: { [id]: m } });
      guide = g;
      if (m) next(id, g);
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  async function saveChanges() {
    busy = true;
    error = '';
    try {
      const g = await api.setGuide(rev.id, { changes: ticks });
      guide = g;
      next('changes', g);
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  async function deleteRevision() {
    busy = true;
    error = '';
    try {
      const p = await api.deleteRevision(rev.id);
      onchange(p);
      location.hash = tabHref(project.id, 'hardware');
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  function toggle(id: Id) {
    picked = open === id ? '' : id;
    editProject = false;
  }
  const onBench = $derived(rev.controllers.some((c) => c.id === bench.controllerId));
</script>

<div class="guide">
  <div class="head">
    <p class="crumb"><a href={tabHref(project.id, 'overview', rev.id)}>{project.name}</a> › <strong>Set up {rev.name}</strong></p>
    <span class="spacer"></span>
    <a class="btn small ghost" href={tabHref(project.id, 'overview', rev.id)}>{finished ? 'Overview' : 'Leave for now'}</a>
  </div>
  {#if guide && guide.total}
    <div class="prog" aria-label="Progress">
      <span>{guide.done} of {guide.total} done</span>
      <span class="bar" aria-hidden="true"><i style="width: {Math.round((guide.done / guide.total) * 100)}%"></i></span>
      {#if skipped}<span>{skipped} skipped</span>{/if}
    </div>
  {/if}
  {#if error}<div class="s-banner" role="alert">{error}</div>{/if}

  {#if !guide}
    {#if !error}<p class="faint">Loading…</p>{/if}
  {:else}
    <div class="cols" class:two={isRev && before}>
    <ol class="panel steps">
      {#each ids as id, n (id)}
        {@const st = stateOf(id)}
        {@const s = stepOf(id)}
        <li id="step-{id}" class:done={st === 'done' && id !== 'review'} class:skip={st === 'skipped'} class:now={open === id}>
          <button class="title" type="button" aria-expanded={open === id} onclick={() => toggle(id)}>
            <span class="mark" aria-hidden="true">{st === 'done' && id !== 'review' ? '✓' : st === 'skipped' ? '–' : ''}</span>{n + 1}. {titleOf(id)}
            <span class="sr-only">{st === 'done' ? '(done)' : st === 'skipped' ? '(skipped)' : ''}</span>
            {#if open !== id}
              {#if id === 'changes' && guide.asked}<span class="sum">{guide.changes.map((c) => CHANGE_WORDS[c].label.split(':')[0].toLowerCase()).join(' · ') || 'nothing ticked'}</span>
              {:else if s && st === 'open' && s.missing}<span class="sum">{s.missing}</span>
              {:else if s && st === 'skipped'}<span class="sum">skipped</span>
              {:else if s?.summary}<span class="sum">{s.summary}</span>{/if}
            {/if}
          </button>
          {#if open === id}
            <div class="body">
              {#if id === 'changes'}
                <p>{rev.name} started as a copy of {before?.name ?? 'the revision before'}. Tick what is different; the guide then walks through those parts only.</p>
                <div class="ticks">
                  {#each GUIDE_CHANGES as c (c)}
                    <label><input type="checkbox" checked={ticks.includes(c)} onchange={(e) => (ticks = (e.target as HTMLInputElement).checked ? [...ticks, c] : ticks.filter((t) => t !== c))} />
                      <span>{CHANGE_WORDS[c].label}{#if CHANGE_WORDS[c].hint}{' '}<span class="faint">({CHANGE_WORDS[c].hint})</span>{/if}</span></label>
                  {/each}
                </div>
              {:else if id === 'review'}
                <RevisionDiff {project} {rev} />
                {#if confirmDelete}
                  <div class="s-confirm">Delete {rev.name} with its controllers and sensors? {before?.name ?? 'The revision before'} stays as it is{after ? ` and ${after.id === before?.id ? '' : `${after.name} `}is current again` : ''}{rev.sessions ? `; its ${rev.sessions} session${rev.sessions === 1 ? '' : 's'} stay without a revision` : ''}.
                    <button class="btn small danger" type="button" disabled={busy || onBench} onclick={deleteRevision}>Delete</button>
                    <button class="btn small ghost" type="button" onclick={() => (confirmDelete = false)}>Cancel</button>
                  </div>
                {/if}
              {:else}
                <p class="muted intro">{STEP_INTROS[id]}</p>
                {#if s && s.missing && st !== 'done'}<p class="miss">{s.missing}.</p>{/if}
                {#if id === 'project'}
                  {#if editProject}
                    <ProjectForm {project} oncancel={() => (editProject = false)} onsaved={(p) => { editProject = false; onchange(p); }} />
                  {:else}
                    <p><b>{project.name}</b> · awake above {project.wake_threshold_ua / 1000} mA{project.notes ? ` · ${project.notes}` : ''}</p>
                    <div><button class="btn small" type="button" onclick={() => (editProject = true)}>Edit</button></div>
                  {/if}
                {:else if id === 'board'}
                  <ControllersPanel {project} {rev} {onchange} />
                  <div class="row"><BatteryPick {project} {rev} {onchange} /><span class="faint small">No battery (USB or a lab supply)? Press Done.</span></div>
                  <BatteriesCard {project} {onchange} />
                {:else if id === 'sensors'}
                  <SensorsPanel {project} {rev} onchange={onreload} bind:mode={sensorsMode} />
                {:else if id === 'power'}
                  <PowerPanel {rev} onfixsensors={() => { picked = 'sensors'; sensorsMode = rev.sensors.length ? 'edit' : 'add'; }} />
                {:else if id === 'pins'}
                  {#if onBench}<ClipMoves />{/if}
                  <PinsPanel {rev} />
                {:else if id === 'logs'}
                  <LogsPanel {project} {rev} onchange={onreload} />
                {:else if id === 'phases'}
                  <PhasesStep {project} {rev} {onreload} />
                {:else if id === 'upload'}
                  {#each rev.controllers as c (c.id)}
                    <div class="tok"><b>{c.name}</b><TokenRow controllerId={c.id} name={c.name} compact /></div>
                  {:else}
                    <p class="faint">No board yet: add one in step 2.</p>
                  {/each}
                  <p class="small muted"><a href="#/settings/firmware">Settings › Firmware upload</a> has <code>pst_flash.py</code> and the lines for your PlatformIO environment. This step turns green after the first upload.</p>
                {:else if id === 'bench'}
                  <BenchNow {project} />
                  <p class="small muted">A short recording is enough: the Overview then shows sleep, average and charge per wake. <a href={tabHref(project.id, 'live')}>Open Live →</a></p>
                {/if}
              {/if}
              <div class="acts">
                <span class="spacer"></span>
                {#if id === 'changes'}
                  <button class="btn small primary" type="button" disabled={busy} onclick={saveChanges}>{ticks.length ? 'Next' : 'Nothing changed: to the differences'}</button>
                {:else if id === 'review'}
                  {#if !confirmDelete && project.revisions.length > 1}<button class="btn small" type="button" disabled={busy || onBench} title={onBench ? 'Its board is on the bench: pick another one first' : ''} onclick={() => (confirmDelete = true)}>Delete {rev.name}…</button>{/if}
                  <a class="btn small primary" href={tabHref(project.id, 'overview', rev.id)}>Done</a>
                {:else if id !== 'project'}
                  {#if st === 'skipped' || s?.mark}<button class="btn small ghost" type="button" disabled={busy} onclick={() => mark(id, null)}>{st === 'skipped' ? 'Not skipped' : 'Not done'}</button>
                  {:else if st !== 'done'}<button class="btn small ghost" type="button" disabled={busy} onclick={() => mark(id, 'skipped')}>Skip</button>{/if}
                  {#if st === 'done'}<button class="btn small primary" type="button" onclick={() => next(id)}>Next</button>
                  {:else}<button class="btn small primary" type="button" disabled={busy} onclick={() => mark(id, 'done')}>Done</button>{/if}
                {:else}
                  <button class="btn small primary" type="button" onclick={() => next(id)}>Next</button>
                {/if}
              </div>
            </div>
          {/if}
        </li>
      {/each}
    </ol>
    {#if isRev && before}<div class="now-has"><RevisionCard {project} rev={before} /></div>{/if}
    </div>
    {#if finished && !isRev}
      <section class="panel s-card end">
        <p><b>{rev.name} is set up.</b>{skipped ? ` ${skipped} step${skipped === 1 ? ' is' : 's are'} skipped: the Overview lists ${skipped === 1 ? 'it' : 'them'} until you hide it.` : ''}</p>
        <div><a class="btn primary" href={tabHref(project.id, 'overview', rev.id)}>To the Overview</a></div>
      </section>
    {/if}
  {/if}
</div>

<style>
  .guide { display: flex; flex-direction: column; gap: 14px; }
  .head { display: flex; align-items: center; gap: 8px 10px; flex-wrap: wrap; }
  .crumb { margin: 0; font-size: var(--fs-heading); color: var(--muted); }
  .crumb strong { color: var(--text); font-weight: 600; }
  .prog { display: flex; gap: 8px 12px; align-items: center; flex-wrap: wrap; font-size: var(--fs-small); color: var(--muted); }
  .bar { flex: 1 1 160px; max-width: 320px; height: 6px; border-radius: var(--r-pill); background: var(--raised); overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--accent); }
  .cols { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; align-items: start; }
  .cols.two { grid-template-columns: minmax(0, 1fr) 320px; }
  /* what the revision before has: stays in view while the steps scroll, below the top bar */
  .now-has { position: sticky; top: calc(var(--topbar-h, 60px) + 16px); max-height: calc(100vh - var(--topbar-h, 60px) - 32px); overflow: auto; min-width: 0; }
  .steps { list-style: none; margin: 0; padding: 0; }
  li + li { border-top: 1px solid var(--line); }
  li { scroll-margin-top: calc(var(--topbar-h, 60px) + 4px); }
  .title { display: flex; align-items: baseline; gap: 4px 8px; flex-wrap: wrap; width: 100%; padding: 12px 16px; border: 0; background: none; text-align: left; font: inherit; font-weight: 600; cursor: pointer; color: var(--muted); min-height: 44px; }
  li.now .title { color: var(--text); }
  li.done .title { color: var(--ok); }
  li.skip .title { color: var(--faint); }
  .mark { width: 12px; flex: none; }
  .sum { font-weight: 400; font-size: var(--fs-small); color: var(--faint); overflow-wrap: anywhere; }
  li.done .sum { color: var(--muted); }
  .miss { color: var(--warn); }
  .body { padding: 0 16px 16px 36px; display: flex; flex-direction: column; gap: 12px; min-width: 0; }
  .body p { margin: 0; max-width: 75ch; }
  .intro { font-size: var(--fs-body); }
  p.miss { font-size: var(--fs-small); }
  .row { display: flex; align-items: center; gap: 8px 16px; flex-wrap: wrap; }
  .tok { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; }
  .tok b { font-weight: 600; min-width: 80px; }
  .ticks { display: flex; flex-direction: column; gap: 4px; }
  .ticks label { display: flex; gap: 10px; align-items: baseline; padding: 6px 0; cursor: pointer; min-height: 32px; }
  .ticks input { width: 16px; height: 16px; margin: 0; accent-color: var(--accent); flex: none; transform: translateY(3px); }
  .acts { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .small { font-size: var(--fs-small); }
  code { font-family: var(--mono); font-size: var(--fs-small); }
  b { font-weight: 600; }
  .end { display: flex; flex-direction: column; gap: 12px; }
  .end p { margin: 0; }
  @media (max-width: 1080px) {
    .cols.two { grid-template-columns: minmax(0, 1fr); }
    .now-has { position: static; max-height: none; order: -1; }
  }
  @media (max-width: 560px) { .body { padding-left: 16px; } }
</style>
