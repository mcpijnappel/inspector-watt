<script lang="ts">
  // The editor of a set of phase rules: the phases (in order), the wake reason line, and the cycle types. It tries them
  // on a session while you edit (found in 41 / 41 cycles); without a session they can be edited all the same. Used in a
  // project's Phases tab (inline) and in the popup (RulesEditor).
  import { api } from '../lib/api';
  import { freeColor, isRegex, ruleOk, wakeOk, type RuleSet } from '../lib/rules';
  import CycleTypesEditor from './CycleTypesEditor.svelte';

  type Props = {
    set: RuleSet;
    sessionId: number | null;
    view: 'phases' | 'types';
    /** A rule to point out (just added from a log line). */
    highlight?: number | null;
    inline?: boolean;
    /** What the session says: "Found in #14: 41 cycles" (for the foot). */
    status?: string;
    statusBad?: boolean;
  };
  let { set = $bindable(), sessionId, view, highlight = $bindable(null), inline = false, status = $bindable(''), statusBad = $bindable(false) }: Props = $props();

  let counts = $state<{ cycles: number; found: number[]; woken_by: Record<string, number> } | null>(null);
  let testError = $state('');

  const wakeFine = $derived(wakeOk(set.wake));
  const valid = $derived(set.rules.every(ruleOk) && wakeFine);
  const wakeCount = $derived(counts ? Object.values(counts.woken_by).reduce((a, b) => a + b, 0) : 0);
  /** Wake reasons seen in this session (for "Woken by" in the cycle types). */
  const reasons = $derived(Object.keys(counts?.woken_by ?? {}));

  // Try the rules on the session while editing (debounced).
  $effect(() => {
    const snapshot = JSON.stringify(set.rules);
    const wake = set.wake;
    const sid = sessionId;
    if (sid == null || !set.rules.length || !valid) {
      counts = null;
      testError = valid ? '' : wakeFine ? 'Fix the marked pattern' : 'Fix the wake reason line';
      return;
    }
    let on = true;
    const t = setTimeout(() => {
      api.testRules(sid, JSON.parse(snapshot), wake).then((c) => { if (on) { counts = c; testError = ''; } })
        .catch((e) => { if (on) { counts = null; testError = (e as Error).message; } });
    }, 350);
    return () => { on = false; clearTimeout(t); };
  });
  $effect(() => {
    statusBad = !!testError;
    status = testError || (sessionId == null ? '' : !set.rules.length ? '' : counts ? `Found in #${sessionId}: ${counts.cycles} cycle${counts.cycles === 1 ? '' : 's'}` : 'Counting…');
  });

  function move(i: number, d: number) {
    const j = i + d;
    if (j < 0 || j >= set.rules.length) return;
    const r = [...set.rules];
    [r[i], r[j]] = [r[j], r[i]];
    set.rules = r;
    highlight = j;
  }
  function add() {
    set.rules = [...set.rules, { name: 'New phase', color: freeColor(set.rules), match: 'contains', pattern: '', snap: false }];
    highlight = set.rules.length - 1;
  }
  function remove(i: number) {
    set.rules = set.rules.filter((_, k) => k !== i);
    highlight = null;
  }
  /** Renaming a phase renames it in the cycle types too. */
  function rename(i: number, v: string) {
    const old = set.rules[i].name;
    set.rules[i].name = v;
    if (!old || old === v || set.rules.some((r, k) => k !== i && r.name === old)) return;
    const sw = (n: string) => (n === old ? v : n);
    set.types = set.types.map((t) => ({ ...t, begin: sw(t.begin), end: t.end ? { ...t.end, phase: sw(t.end.phase) } : null, must: t.must.map(sw), exclude: t.exclude.map(sw) }));
  }
</script>

{#if view === 'types'}
  <CycleTypesEditor {sessionId} rules={set.rules} bind:types={set.types} wakePattern={set.wake} {valid} {reasons} {inline} />
{:else}
  <div class="rules" class:inline>
    {#each set.rules as r, i (i)}
      <div class="rule" class:hl={highlight === i}>
        <div class="top">
          <span class="n mono">{i + 1}</span>
          <input class="color" type="color" bind:value={r.color} aria-label="Colour of {r.name}" />
          <input class="input name" type="text" value={r.name} oninput={(e) => rename(i, (e.target as HTMLInputElement).value)} maxlength="60" aria-label="Phase name" />
          {#if counts}
            {@const f = counts.found[i] ?? 0}
            <span class="found" class:low={!counts.cycles || f < counts.cycles * 0.9} title="In {f} of {counts.cycles} cycles">{f} / {counts.cycles}</span>
          {/if}
          <span class="btns">
            <button class="btn small ghost icon" type="button" aria-label="Move {r.name} up" disabled={i === 0} onclick={() => move(i, -1)}>↑</button>
            <button class="btn small ghost icon" type="button" aria-label="Move {r.name} down" disabled={i === set.rules.length - 1} onclick={() => move(i, 1)}>↓</button>
            <button class="btn small ghost icon" type="button" aria-label="Delete {r.name}" onclick={() => remove(i)}>×</button>
          </span>
        </div>
        <div class="bottom">
          <span class="muted small">{i === 0 ? 'cycle starts at' : 'starts at'} log line</span>
          <select class="input small match" bind:value={r.match} aria-label="Match type">
            <option value="contains">contains</option>
            <option value="regex">regex</option>
          </select>
          <input class="input small pattern mono" class:bad={!ruleOk(r)} type="text" bind:value={r.pattern} aria-label="Text of the log line" />
          <label class="check small" title="Move the boundary onto the nearest current step (±20 ms) in the raw data"><input type="checkbox" bind:checked={r.snap} />snap to current step</label>
        </div>
      </div>
    {:else}
      <p class="muted small none">No phase rules yet. Add a phase{inline ? ', or load a preset' : ''}.</p>
    {/each}
    <button class="btn ghost add" type="button" onclick={add}>+ Add phase</button>
    <div class="rule wake">
      <div class="top"><strong class="small">Wake reason</strong><span class="muted small">the log line that says what woke the board; the reason goes in brackets</span>
        {#if counts}<span class="found" class:low={!counts.cycles || wakeCount < counts.cycles * 0.9}>{wakeCount} / {counts.cycles}</span>{/if}
      </div>
      <div class="bottom">
        <span class="muted small">regex</span>
        <input class="input small pattern mono" class:bad={!wakeFine} type="text" bind:value={set.wake} placeholder={'Wake source: (.+)   (empty: lines like "Wake source: Timer")'} aria-label="Wake reason line" />
      </div>
      {#if counts && reasons.length}
        <div class="bottom muted small">Found: {Object.entries(counts.woken_by).map(([r, n]) => `${n} ${r}`).join(' · ')}</div>
      {/if}
    </div>
  </div>
{/if}

<style>
  .small { font-size: var(--fs-small); }
  .input.small { min-height: 32px; width: auto; }
  .rules { padding: 12px; display: flex; flex-direction: column; gap: 8px; max-height: 58vh; overflow: auto; }
  .rules.inline { max-height: none; overflow: visible; }
  .none { margin: 0; padding: 4px 2px; }
  .rule { border: 1px solid var(--line); border-radius: var(--r-panel); padding: 8px 12px; display: flex; flex-direction: column; gap: 8px; }
  .rule.hl { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
  .top, .bottom { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .bottom { padding-left: 24px; }
  .n { width: 16px; color: var(--faint); font-size: var(--fs-small); }
  .color { width: 28px; height: 28px; padding: 0; border: 1px solid var(--line); border-radius: var(--r-control); background: none; cursor: pointer; }
  .name { flex: 1 1 120px; min-width: 0; min-height: 32px; font-weight: 600; }
  .btns { display: inline-flex; gap: 4px; }
  .match { width: 100px; }
  .pattern { flex: 1 1 200px; min-width: 0; }
  .bad { border-color: var(--rec); }
  .found { font-family: var(--mono); font-size: var(--fs-small); padding: 3px 8px; border-radius: var(--r-pill); color: var(--ok); background: var(--ok-bg); font-variant-numeric: tabular-nums; }
  .found.low { color: var(--warn); background: var(--warn-bg); }
  .add { border-style: dashed; }
  @media (max-width: 720px) { .bottom { padding-left: 0; } .color { width: 44px; height: 44px; } .wake .pattern { flex-basis: 100%; } }
</style>
