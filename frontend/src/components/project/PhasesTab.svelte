<script lang="ts">
  // Phases: the phase rules and cycle types of this project, edited here next to a session's log. A project has its own
  // rules (copied from a preset once); a revision follows them unless it has its own. What you edit is the picked
  // revision's. The log on the right is of the newest session read with these rules (or another of them): the rules are
  // tried on it, and a line can become a rule.
  import { untrack } from 'svelte';
  import { api, type CycleRow, type Profile, type Project, type Revision, type SessionSummary } from '../../lib/api';
  import { fmtSessionTime } from '../../lib/format';
  import type { LiveLine } from '../../lib/live.svelte';
  import { freeColor, problemOf, ruleOf, rulesOf, sessionsText, toPatch, type RuleSet } from '../../lib/rules';
  import { otherColor } from '../../lib/palette';
  import { drafts } from '../../lib/rulesdraft';
  import LogPanel, { type PhaseMark } from '../LogPanel.svelte';
  import RulesForm, { type Tested } from '../RulesForm.svelte';
  import LoadPreset from './LoadPreset.svelte';
  import SavePreset from './SavePreset.svelte';

  let { project, rev, onchange }: { project: Project; rev: Revision; onchange: (p: Project) => void } = $props();

  let all = $state<Profile[]>([]);
  let sessions = $state<SessionSummary[]>([]);
  let loaded = $state(false);
  let profile = $state<Profile | null>(null);
  let set = $state<RuleSet>(rulesOf(null));
  let saved = $state('');
  let view = $state<'phases' | 'types'>('phases');
  let highlight = $state<number | null>(null);
  let status = $state('');
  let statusBad = $state(false);
  let busy = $state(false);
  let error = $state('');
  let note = $state('');
  let dialog = $state<'load' | 'save' | null>(null);
  let confirmFollow = $state(false);

  const profileId = $derived(rev.profile_id ?? project.profile_id);
  const own = $derived(rev.profile_id != null);
  const presets = $derived(all.filter((p) => p.project_id == null));
  const dirty = $derived(loaded && JSON.stringify(set) !== saved);
  const problem = $derived(problemOf(set));
  /** The revisions these rules are for, and the sessions read with them. */
  const followers = $derived(own ? [rev.name] : project.revisions.filter((r) => r.profile_id == null).map((r) => r.name));
  const mine = $derived(sessions.filter((s) => s.profile_id === profileId));
  const target = $derived(own ? `${project.name} ${rev.name}` : project.name);

  function use(p: Profile | null) {
    profile = p;
    const s = rulesOf(p);
    saved = JSON.stringify(s);
    set = s;
    highlight = null;
  }
  async function load() {
    const id = profileId;
    try {
      const [ps, ss] = await Promise.all([api.profiles(), api.sessions()]);
      all = ps;
      sessions = ss;
      use(ps.find((p) => p.id === id) ?? null);
      // edits that weren't saved when the page was left, if the rules are still the ones they started from
      const d = drafts.get(id);
      if (d && d.from === saved) set = JSON.parse(d.set);
      loaded = true;
    } catch (e) {
      error = (e as Error).message;
    }
  }
  $effect(() => {
    void profileId;
    untrack(() => {
      loaded = false;
      void load();
    });
  });
  $effect(() => {
    if (!loaded) return;
    if (dirty) drafts.set(profileId, { set: JSON.stringify(set), from: saved });
    else drafts.delete(profileId);
  });
  $effect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  });

  async function act(fn: () => Promise<void>) {
    busy = true;
    error = '';
    note = '';
    try {
      await fn();
    } catch (e) {
      error = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  const refresh = async () => onchange(await api.project(project.id));
  const save = () => act(async () => {
    use(await api.updateProfile(profileId, toPatch(set)));
    note = 'Saved.';
    await Promise.all([refresh(), loadCycles(sid)]);
  });
  const discard = () => {
    use(profile);
    note = '';
  };
  const giveOwn = () => act(async () => onchange(await api.ownRules(rev.id)));
  const follow = () => act(async () => {
    confirmFollow = false;
    drafts.delete(profileId);
    onchange(await api.projectRules(rev.id));
  });

  // the log: the newest of the sessions read with these rules, or the one picked
  let picked = $state<number | null>(null);
  const session = $derived(mine.find((s) => s.id === picked) ?? mine[0] ?? null);
  const sid = $derived(session?.id ?? null);
  let lines = $state<LiveLine[]>([]);
  let cycles = $state<CycleRow[]>([]);
  let logBusy = $state(false);
  let selected = $state<LiveLine | null>(null);
  const LIMIT = 2000;

  // Which line starts which phase, from the rules as they are now (saved or not), and the phase each line falls in.
  let tested = $state<Tested | null>(null);
  let logPanel = $state<ReturnType<typeof LogPanel>>();
  const marks = $derived.by(() => {
    const out: (PhaseMark | null)[] = [];
    const t = tested;
    if (!t || t.sid !== sid || t.markLines !== lines.length || !lines.length) return out; // not for this log (yet)
    const starts = new Map(t.marks);
    let cur: PhaseMark | null = null;
    for (let i = 0; i < lines.length; i++) {
      const k = starts.get(i);
      const r = k == null ? null : t.rules[k];
      if (r) {
        cur = { color: r.color || otherColor() };
        out.push({ ...cur, name: r.name || `Phase ${k! + 1}` });
      } else out.push(cur);
    }
    return out;
  });
  const phaseOf = (l: LiveLine) => marks[l.seq] ?? null;
  /** Each rule's start lines in the log, and which one its name showed last. */
  const startsOf = $derived.by(() => {
    const m = new Map<number, number[]>();
    if (!marks.length) return m;
    for (const [line, k] of tested?.marks ?? []) m.set(k, [...(m.get(k) ?? []), line]);
    return m;
  });
  let lastShown = new Map<number, number>();
  function showRule(i: number) {
    const at = startsOf.get(i) ?? [];
    if (!at.length) {
      note = tested ? `${set.rules[i]?.name || 'That phase'} doesn't start in the ${lines.length} lines shown.` : '';
      return;
    }
    const next = at.find((x) => x > (lastShown.get(i) ?? -1)) ?? at[0];
    lastShown.set(i, next);
    note = '';
    logPanel?.reveal(next);
  }

  async function loadCycles(id: number | null) {
    cycles = [];
    if (id == null) return;
    const r = await api.phases(id).catch(() => null);
    if (sid === id) cycles = r?.cycles ?? [];
  }
  $effect(() => {
    const s = session;
    if (s?.id === untrack(() => shown)) return;
    untrack(() => void loadLog(s));
  });
  let shown: number | null = null;
  async function loadLog(s: SessionSummary | null) {
    shown = s?.id ?? null;
    lines = [];
    selected = null;
    lastShown = new Map();
    if (!s) return void (cycles = []);
    logBusy = true;
    void loadCycles(s.id);
    const got = await api.sessionLines(s.id, 0, s.duration_s, LIMIT).catch(() => []);
    if (shown !== s.id) return;
    lines = got.map((l, i) => ({ source: l.source, seq: i, wall: Date.parse(l.wall) / 1000, sample_idx: l.sample_idx, text: l.text, x: l.t }));
    logBusy = false;
  }

  /** A new phase that starts at a line like this one, after the phase the line falls in (rules are in time order). */
  function ruleFromLine(line: LiveLine) {
    let at = set.rules.length;
    const t = line.x;
    if (t != null) {
      const c = cycles.find((cc) => cc.t <= t && t < cc.end_t);
      const p = c?.phases.find((pp) => pp[1] <= t && t < pp[2]);
      if (p) at = Math.min(p[0] + 1, at);
    }
    const rules = [...set.rules];
    rules.splice(at, 0, { ...ruleOf(line.text), color: freeColor(rules) });
    set.rules = rules;
    view = 'phases';
    highlight = at;
    note = '';
    queueMicrotask(() => document.querySelector('.rules .rule.hl')?.scrollIntoView({ block: 'center' }));
  }
</script>

{#if error}<div class="s-banner">{error}</div>{/if}
<div class="cols">
  <section class="panel edit" aria-labelledby="rules-h">
    <div class="panel-head">
      <h2 id="rules-h">{own ? `${rev.name}'s own rules` : `${project.name}'s rules`}</h2>
      <div class="seg" role="group" aria-label="Edit">
        <button type="button" aria-pressed={view === 'phases'} onclick={() => (view = 'phases')}>Phases ({set.rules.length})</button>
        <button type="button" aria-pressed={view === 'types'} onclick={() => (view = 'types')}>Cycle types ({set.types.length})</button>
      </div>
      <span class="spacer"></span>
      <button class="btn small ghost" type="button" disabled={!loaded || busy} onclick={() => (dialog = 'load')}>Load a preset…</button>
      <button class="btn small ghost" type="button" disabled={!loaded || busy || dirty || !set.rules.length} title={dirty ? 'Save your changes first' : ''} onclick={() => (dialog = 'save')}>Save to the library…</button>
    </div>
    <div class="scope">
      <span class="muted">{#if project.scratch}Sessions recorded in {project.name} are read with these.{:else}{own ? `Only for ${rev.name}.` : `For ${followers.join(', ')}.`}{/if}
        {mine.length ? ` ${mine.length === 1 ? 'One session is' : `${mine.length} sessions are`} read with them.` : ' No sessions yet.'}</span>
      {#if !project.scratch}
        {#if !own}{#if project.revisions.length > 1}<button class="linkbtn" type="button" disabled={busy || dirty} title={dirty ? 'Save your changes first' : `A copy of ${project.name}'s, to change for ${rev.name} only`} onclick={giveOwn}>Give {rev.name} its own rules</button>{/if}
        {:else if !confirmFollow}<button class="linkbtn" type="button" disabled={busy} onclick={() => (confirmFollow = true)}>Follow {project.name}'s rules again…</button>{/if}
      {/if}
    </div>
    {#if confirmFollow && own}
      <div class="confirm"><div class="s-confirm">{rev.name}'s own rules go{#if mine.length}, and its {sessionsText(mine.length)} {mine.length === 1 ? 'is' : 'are'} read with {project.name}'s{/if}.
        <button class="btn small danger" type="button" onclick={follow}>Follow {project.name}</button>
        <button class="btn small ghost" type="button" onclick={() => (confirmFollow = false)}>Cancel</button></div></div>
    {/if}
    {#if view === 'phases'}<p class="intro">A phase starts at the first log line that matches its rule and runs until the next phase starts. The <strong>first rule starts a new cycle</strong>.</p>{/if}
    {#if loaded}<RulesForm bind:set sessionId={sid} {view} bind:highlight bind:status bind:statusBad inline markLines={lines.length} bind:tested
      onjump={(line) => logPanel?.reveal(line)} onrule={showRule} />{:else}<p class="intro">Loading…</p>{/if}
    <div class="foot">
      <span class:error={statusBad} class:muted={!statusBad}>{status}</span>
      {#if dirty && problem}<span class="error">{problem}</span>{:else if dirty}<span class="unsaved">Unsaved changes</span>{:else if note}<span class="muted">{note}</span>{/if}
      <span class="spacer"></span>
      <button class="btn ghost" type="button" disabled={!dirty || busy} onclick={discard}>Discard</button>
      <button class="btn primary" type="button" disabled={!dirty || busy || !!problem} onclick={save}>{busy ? 'Saving…' : 'Save'}</button>
    </div>
  </section>

  <div class="log">
    {#if session}
      <LogPanel bind:this={logPanel} {lines} {phaseOf} selected={selected?.seq ?? null} onselect={(l) => (selected = selected?.seq === l.seq ? null : l)} oncontext={(l) => ruleFromLine(l)}
        timeOf={(l) => fmtSessionTime(l.x ?? 0, 0.5)} follow={false}
        status={logBusy ? 'Loading…' : lines.length >= LIMIT ? `The first ${LIMIT} lines` : `${lines.length} lines`} empty={logBusy ? 'Loading…' : 'No log lines in this session'}>
        {#snippet head()}
          <select class="input pick" value={session.id} onchange={(e) => (picked = Number((e.target as HTMLSelectElement).value))} aria-label="Session whose log is shown">
            {#each mine as s (s.id)}<option value={s.id}>#{s.id} {s.name}</option>{/each}
          </select>
        {/snippet}
      </LogPanel>
      <div class="linebar">
        {#if selected}
          <span class="mono line" title={selected.text}>{selected.text}</span>
          <button class="btn small" type="button" onclick={() => selected && ruleFromLine(selected)}>Start a phase here</button>
        {:else}
          <span class="muted small">Click a line to start a phase there (or right-click it).</span>
        {/if}
      </div>
    {:else if loaded}
      <section class="panel nolog"><h2>Serial log</h2><p class="muted">No session of {target} yet. Record one and its log shows here, with how often each rule is found. The rules can be edited already.</p></section>
    {/if}
  </div>
</div>

{#if dialog === 'load' && profile}
  <LoadPreset target={profile} {presets} sessions={mine.length} {dirty} onclose={() => (dialog = null)}
    onloaded={(p) => { dialog = null; use(p); note = 'Preset loaded.'; void refresh(); void loadCycles(sid); }} />
{:else if dialog === 'save' && profile}
  <SavePreset source={profile} {presets} onclose={() => (dialog = null)}
    onsaved={(p) => { dialog = null; note = `Saved in the Library as ${p.name}.`; all = [...all.filter((x) => x.id !== p.id), p]; }} />
{/if}

<style>
  .cols { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 16px; align-items: start; }
  .scope { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 16px; padding: 8px 16px; border-bottom: 1px solid var(--line); font-size: var(--fs-small); }
  .scope .linkbtn { font-size: var(--fs-small); }
  .confirm { padding: 8px 16px; border-bottom: 1px solid var(--line); }
  .intro { margin: 0; padding: 12px 16px 0; font-size: var(--fs-small); color: var(--muted); }
  .foot { position: sticky; bottom: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 12px 16px; border-top: 1px solid var(--line); background: var(--panel); border-radius: 0 0 var(--r-popover) var(--r-popover); font-size: var(--fs-body); }
  .unsaved { color: var(--warn); }
  .log { position: sticky; top: 80px; display: flex; flex-direction: column; gap: 8px; min-width: 0; height: calc(100vh - 190px); min-height: 420px; }
  .log > :global(.log) { flex: 1 1 0; }
  .pick { min-height: 32px; width: auto; max-width: 220px; font-size: var(--fs-small); }
  .linebar { display: flex; align-items: center; gap: 8px; min-height: 32px; }
  .line { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-small); }
  .nolog { padding: 12px 16px; display: flex; flex-direction: column; gap: 8px; }
  .nolog h2 { margin: 0; font-size: var(--fs-heading); font-weight: 600; }
  .nolog p { margin: 0; font-size: var(--fs-body); }
  @media (max-width: 1000px) {
    .cols { grid-template-columns: minmax(0, 1fr); }
    .log { position: static; height: auto; min-height: 0; }
    .log > :global(.log) { flex: none; height: 420px; }
  }
  @media (max-width: 720px) { .foot { bottom: 64px; } }
  @media (pointer: coarse) { .scope .linkbtn { min-height: 44px; } }
</style>
