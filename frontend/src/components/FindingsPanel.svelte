<script lang="ts">
  // A session's findings (lib/findings.ts): people's own first, then what the app found. Pick one and the chart shows its
  // place. Add one about a piece of the line: the page gives the piece (the selection), this has the form.
  import { tick } from 'svelte';
  import type { SessionStats } from '../lib/api';
  import { detail, nothing, othersWords, sentence, type Finding, type Findings, type OwnFinding } from '../lib/findings';
  import { fmtAmps, fmtCharge, fmtSessionTime, fmtSpan } from '../lib/format';
  import type { Range } from '../lib/live.svelte';
  import { sessionHref } from '../lib/router.svelte';

  type Props = {
    result: Findings | null;
    error?: string;
    selected: string | null;
    step: number;
    session: { running: boolean; current: boolean; lines: number };
    phase: (rule: number) => string | undefined;
    /** Next to each other where there's room (under the chart). */
    wide?: boolean;
    /** The form: for a new one, or to change one. */
    form: { id: number | null } | null;
    /** The piece it's about, and what was measured there. */
    piece: Range | null;
    stats: SessionStats | null;
    onpick: (f: Finding) => void;
    onstep: (k: number) => void;
    onform: (f: OwnFinding | 'new' | null) => void;
    onwhole: () => void;
    onsave: (text: string) => Promise<void>;
    ondelete: (f: OwnFinding) => Promise<void>;
    onhide: (f: Finding, hidden: boolean) => Promise<void>;
  };
  let { result, error = '', selected, step, session, phase, wide = false, form, piece, stats, onpick, onstep, onform, onwhole, onsave, ondelete, onhide }: Props = $props();

  const MAX = 500;
  let text = $state('');
  let failed = $state('');
  let busy = $state(false);
  let sure = $state(false);
  let showHidden = $state(false);
  let input = $state<HTMLTextAreaElement>();
  let root = $state<HTMLElement>();

  const nameOf = (f: Finding) => (f.rule == null ? undefined : phase(f.rule));
  const list = $derived(result?.findings ?? []);
  const editing = $derived(form?.id != null ? list.find((f): f is OwnFinding => f.kind === 'own' && f.id === form!.id) ?? null : null);

  // a form that opens: its text, and the keyboard in it
  let open: number | null | undefined;
  let add = $state<HTMLButtonElement>();
  $effect(() => {
    const id = form ? form.id : undefined;
    if (id === open) return;
    open = id;
    if (id === undefined) {
      // closed: the keyboard goes back to where it came from, when it was in the form
      void tick().then(() => { if (document.activeElement === document.body) add?.focus({ preventScroll: true }); });
      return;
    }
    text = editing?.text ?? '';
    failed = '';
    void tick().then(() => input?.focus({ preventScroll: true }));
  });
  $effect(() => {
    void selected;
    sure = false;
  });
  // picked on the chart: its row comes into view in a long list, without moving the page
  $effect(() => {
    if (!selected || !root) return;
    const row = root.querySelector<HTMLElement>(`[data-key="${CSS.escape(selected)}"]`);
    if (row && root.scrollHeight > root.clientHeight) root.scrollTop = Math.min(row.offsetTop, Math.max(root.scrollTop, row.offsetTop + row.offsetHeight - root.clientHeight));
  });

  async function run(what: () => Promise<void>) {
    busy = true;
    failed = '';
    try {
      await what();
    } catch (e) {
      failed = (e as Error).message;
    } finally {
      busy = false;
    }
  }
  const save = () => { if (text.trim() && piece && !busy) void run(() => onsave(text.trim())); };
  function keys(e: KeyboardEvent) {
    if (e.key === 'Escape') onform(null);
    else if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault(); // a sentence has no lines
      save();
    }
  }
</script>

{#snippet theForm()}
  <form class="form" onsubmit={(e) => { e.preventDefault(); save(); }}>
    {#if piece}
      <p class="piece"><b class="mono">{fmtSessionTime(piece.a, piece.b - piece.a)} – {fmtSessionTime(piece.b, piece.b - piece.a)}</b>
        <span>{fmtSpan(piece.b - piece.a)}{#if session.current}{' · '}{stats ? `${fmtAmps(stats.mean_a)} on average · ${fmtCharge(stats.charge_c)}` : 'measuring…'}{/if}</span></p>
    {:else}
      <p class="piece"><b>Drag over the {session.current ? 'line' : 'timeline'}</b><span>to pick the piece it's about, or <button class="link" type="button" onclick={() => { onwhole(); input?.focus({ preventScroll: true }); }}>use what's in view</button></span></p>
    {/if}
    <textarea class="input" bind:this={input} bind:value={text} rows="2" maxlength={MAX} onkeydown={keys} aria-label="What did you find?" placeholder="What did you find?"></textarea>
    <div class="acts"><button class="btn small primary" type="submit" disabled={busy || !piece || !text.trim()}>Save</button><button class="btn small ghost" type="button" onclick={() => onform(null)}>Cancel</button>
      {#if piece}<span class="muted">Drag again for another piece</span>{/if}</div>
    {#if failed}<p class="error" role="alert">{failed}</p>{/if}
  </form>
{/snippet}

<section class="panel findings" aria-label="Findings">
  <div class="head"><h2>Findings</h2>{#if form?.id !== null}<button class="btn small ghost" type="button" bind:this={add} onclick={() => onform('new')}>+ Add</button>{/if}</div>
  {#if form && !editing}{@render theForm()}{/if}
  {#if !result}
    <div class="note" role="status">{#if error}<p class="error">The findings couldn't be loaded: {error}</p>{:else}<p class="muted loading">Loading…</p>{/if}</div>
  {:else}
    {#if list.length}
      <ol class:wide bind:this={root}>
        {#each list as f (f.key)}
          {@const on = f.key === selected}
          <li class:on data-key={f.key}>
            {#if editing && editing.key === f.key}{@render theForm()}
            {:else}
              <button class="row" type="button" aria-pressed={on} onclick={() => onpick(f)}>
                <span class="n">{f.n}</span>
                <span class="say">{#each sentence(f) as p, i (i)}{#if p.strong}<b>{p.text}</b>{:else}{p.text}{/if}{/each}<small>{detail(f, nameOf(f), session.current)}</small></span>
              </button>
              {#if on}
                <div class="acts">
                  {#if f.times && f.times.length > 1}
                    {@const n = f.times.length}
                    <span class="steps"><button class="btn small ghost icon" type="button" aria-label="The time before" onclick={() => onstep((step + n - 1) % n)}>‹</button><span class="mono">{step + 1} of {n}</span><button class="btn small ghost icon" type="button" aria-label="The next time" onclick={() => onstep((step + 1) % n)}>›</button></span>
                  {/if}
                  {#if f.kind === 'own'}
                    {#if sure}<span>Delete this finding?</span><button class="btn small danger" type="button" disabled={busy} onclick={() => run(() => ondelete(f))}>Delete</button><button class="btn small ghost" type="button" onclick={() => (sure = false)}>Keep</button>
                    {:else}<button class="btn small ghost" type="button" onclick={() => onform(f)}>Edit</button><button class="btn small ghost" type="button" onclick={() => (sure = true)}>Delete</button>{/if}
                  {:else}
                    {#if f.kind === 'sleep'}<a class="btn small ghost" href={sessionHref(f.other)}>Open #{f.other.id}</a>{/if}
                    <button class="btn small ghost" type="button" disabled={busy} title="Only in this session" onclick={() => run(() => onhide(f, true))}>Hide</button>
                  {/if}
                </div>
                {#if failed && !form}<p class="error" role="alert">{failed}</p>{/if}
              {/if}
            {/if}
          </li>
        {/each}
      </ol>
    {:else if !form}
      <div class="note"><p class="muted">{result.hidden.length ? 'Everything the app found is hidden.' : nothing(result, session)} {#if !session.running}Add what you find yourself.{/if}</p></div>
    {/if}
    {#if result.others.messages || result.hidden.length}
      <div class="foot">
        {#if result.others.messages}<p>{othersWords(result.others)}</p>{/if}
        {#if result.hidden.length}
          <button class="link" type="button" aria-expanded={showHidden} onclick={() => (showHidden = !showHidden)}>{result.hidden.length} hidden</button>
          {#if showHidden}
            <ul>{#each result.hidden as f (f.key)}<li><span>{#each sentence(f) as p, i (i)}{p.text}{/each}</span><button class="btn small ghost" type="button" disabled={busy} onclick={() => run(() => onhide(f, false))}>Show again</button></li>{/each}</ul>
          {/if}
        {/if}
      </div>
    {/if}
  {/if}
</section>

<style>
  .findings { display: flex; flex-direction: column; min-width: 0; padding: 12px 10px; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 30px; padding: 0 6px 4px; }
  h2 { margin: 0; font-size: var(--fs-heading); font-weight: 600; }
  p { margin: 0; line-height: 1.45; }
  ol, ul { margin: 0; padding: 0; list-style: none; }
  ol { position: relative; max-height: 600px; overflow: auto; }
  ol.wide { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); align-items: start; gap: 0 12px; max-height: none; }
  li { border-radius: 8px; }
  li.on { background: var(--sel); }
  .row { display: grid; grid-template-columns: 24px minmax(0, 1fr); gap: 10px; width: 100%; padding: 8px 6px; border: 0; border-radius: 8px; background: transparent; color: inherit; font: inherit; text-align: left; cursor: pointer; }
  .row:hover { background: var(--raised); }
  li.on .row:hover { background: transparent; }
  .n { display: grid; place-items: center; width: 24px; height: 24px; border: 1.5px solid var(--text); border-radius: 50%; font-size: var(--fs-small); font-weight: 600; font-variant-numeric: tabular-nums; }
  li.on .n { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
  .say { font-size: var(--fs-heading); line-height: 1.4; overflow-wrap: anywhere; }
  .say b { font-weight: 600; font-variant-numeric: tabular-nums; }
  .say small { display: block; margin-top: 1px; font-size: var(--fs-small); color: var(--muted); }
  .acts { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 0 6px 8px 40px; font-size: var(--fs-small); }
  .steps { display: inline-flex; align-items: center; gap: 2px; margin-left: -6px; }
  .danger { color: var(--rec); }
  .form { display: flex; flex-direction: column; gap: 8px; margin: 2px 6px 8px; }
  li .form { margin: 8px 6px; }
  .form .acts { padding: 0; }
  .piece { display: flex; flex-wrap: wrap; gap: 2px 10px; font-size: var(--fs-body); color: var(--muted); }
  .piece b { color: var(--text); font-weight: 600; }
  textarea { width: 100%; min-height: 60px; padding: 8px 10px; resize: vertical; font: inherit; font-size: var(--fs-heading); line-height: 1.4; }
  .note { padding: 6px; font-size: var(--fs-body); }
  .error { color: var(--rec); font-size: var(--fs-body); }
  li > .error { padding: 0 6px 8px 40px; }
  .foot { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; padding: 6px 6px 0; font-size: var(--fs-small); color: var(--muted); }
  .foot ul { align-self: stretch; }
  .foot li { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 4px 0; }
  .foot li span { min-width: 0; overflow-wrap: anywhere; }
  .link { padding: 0; border: 0; background: transparent; color: var(--accent); font: inherit; cursor: pointer; }
  .link:hover { text-decoration: underline; }
  .foot .link { padding: 4px 0; }
  @media (pointer: coarse) { .foot .link { min-height: 44px; } }
</style>
