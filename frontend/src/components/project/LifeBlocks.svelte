<script lang="ts">
  // The Overview's blocks: one per phase, as big as the charge it uses, with its piece of the current line. All lines
  // share one linear scale, so a low one is low. A recording without complete wakes is one block.
  import { api, type CountedSession, type Trace } from '../../lib/api';
  import { blocks as place, fit, pct, type Fit, type Rect } from '../../lib/days';
  import { sentence } from '../../lib/findings';
  import { fmtCharge, fmtSpan } from '../../lib/format';
  import { drawGlow, fadeFill, outline, rampStroke, STEP, TOLERANCE, type Point, type Ramp } from '../../lib/glow';
  import { findingHref, sessionHref } from '../../lib/router.svelte';
  import { theme } from '../../lib/theme.svelte';

  type Props = { session: CountedSession; /** which of its options is picked */ option: number; phasesHref: string };
  let { session, option, phasesHref }: Props = $props();

  const POINTS = 600;
  /** Lines to load: more blocks than this don't get room for one. */
  const LINES = 6;
  const PHONE = 560;
  /** Sentences under the blocks: more are on the session's page. */
  const FINDINGS = 4;
  /** --fs-block and --fs-block-small (app.css). */
  const LARGE = 52;
  const SMALL = 30;
  /** "2.40 s": a typical time, so no milliseconds. */
  const time = (s: number) => (s >= 1 && s < 60 ? `${s.toPrecision(3)} s` : fmtSpan(s));

  let w = $state(0);
  let h = $state(0);

  type Block = { key: string; name: string; color: string | null; share: number; detail: string; span: [number, number] | null };
  const opt = $derived(session.options[option] ?? session.options[0]);
  const list = $derived.by((): Block[] => {
    if (session.how === 'whole') {
      const c = session.avg_a == null ? null : session.avg_a * session.duration_s;
      return [{ key: 'all', name: 'Whole recording', color: null, share: 1, detail: `${fmtCharge(c)} in ${fmtSpan(session.duration_s)}`, span: [0, session.duration_s] }];
    }
    return session.blocks.map((b) => {
      // sleeping longer: this phase gets what the longer wait adds
      const s = b.duration_s + (b.sleep ? opt.every_s - session.options[0].every_s : 0);
      const some = b.in_wakes < (session.wakes ?? 0) ? `, in ${b.in_wakes} of ${session.wakes} wakes` : '';
      return { key: String(b.rule), name: b.phase, color: b.color, share: opt.shares[b.rule] ?? 0, detail: `${fmtCharge((b.mean_a ?? 0) * s)} in ${time(s)}${some}`, span: b.span };
    });
  });

  /** The ones that belong to a phase; its block has their numbers. */
  const findings = $derived(session.how === 'wakes' ? session.findings.filter((f) => f.rule != null).slice(0, FINDINGS) : []);
  const numbers = (key: string) => findings.filter((f) => String(f.rule) === key);

  type Shown = Block & { rect: Rect; kind: Fit; px: number };
  const shown = $derived.by((): Shown[] => {
    if (!w || !h) return [];
    const by = new Map(list.map((b) => [b.key, b]));
    return place(list, w, h, w < PHONE ? 'y' : 'x').map((rect) => {
      const b = by.get(rect.key)!;
      const large = w < PHONE ? 'none' : fit(b.name, rect, LARGE);
      const px = large === 'big' ? LARGE : SMALL;
      return { ...b, rect, px, kind: large === 'big' ? large : fit(b.name, rect, px) };
    });
  });
  /** In the drawing without a name, or too small to draw at all. */
  const unnamed = $derived(w ? list.filter((b) => !shown.some((s) => s.key === b.key && s.kind !== 'none')).sort((a, b) => b.share - a.share) : []);

  let traces = $state.raw<Record<string, Trace>>({});
  const want = $derived(JSON.stringify(list.slice(0, LINES).filter((b) => b.span).map((b) => [b.key, ...b.span!])));
  $effect(() => {
    const id = session.id;
    const spans = JSON.parse(want) as [string, number, number][];
    const stop = new AbortController();
    traces = {};
    void Promise.all(spans.map(([key, a, b]) => api.trace(id, a, b, POINTS, stop.signal).then((t) => [key, t] as const, () => null))).then((got) => {
      if (!stop.signal.aborted) traces = Object.fromEntries(got.filter((g) => g != null));
    });
    return () => stop.abort();
  });
  const peak = $derived(Math.max(1e-9, ...Object.values(traces).flatMap((t) => t.mean.map((v) => v ?? 0))));

  /** The height the line gets: the lower part, under the text. */
  const room = (s: Shown) => Math.min(s.rect.h * 0.58, s.rect.h - (s.kind === 'big' ? s.px * 2.3 : s.kind === 'small' ? 62 : 0));
  const lined = (s: Shown) => s.kind !== 'row' && s.rect.w >= 24 && room(s) >= 24 && !!traces[s.key];

  function line(canvas: HTMLCanvasElement, p: { t: Trace; w: number; h: number; peak: number; theme: string }) {
    const draw = ({ t, w, h, peak }: typeof p) => {
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      const ctx = canvas.getContext('2d');
      if (!ctx || !t.x.length) return;
      const css = getComputedStyle(document.documentElement);
      const ramp = ['--current-low', '--current', '--current-high'].map((n) => css.getPropertyValue(n).trim()) as unknown as Ramp;
      const box = { left: 0, top: 0, width: canvas.width, height: canvas.height };
      const pad = 8 * dpr; // room for the glow above a peak and under sleep
      const inner = canvas.height - 2 * pad;
      const span = t.end_s - t.start_s || 1;
      const at = (i: number): Point | null => {
        const v = t.mean[i];
        return v == null ? null : [((t.x[i] - t.start_s) / span) * canvas.width, pad + (1 - Math.max(0, v) / peak) * inner];
      };
      const stroke = rampStroke(ctx, box, (f) => (1 - (f * canvas.height - pad) / inner) * peak, ramp);
      ctx.beginPath();
      let pen = false;
      for (let i = 0; i < t.x.length; i++) {
        const q = at(i);
        if (q) ctx[pen ? 'lineTo' : 'moveTo'](q[0], q[1]);
        pen = q != null;
      }
      ctx.lineWidth = 2 * dpr;
      ctx.lineJoin = 'round';
      ctx.strokeStyle = stroke;
      ctx.stroke();
      drawGlow(ctx, box, dpr, outline(0, t.x.length - 1, at, STEP * dpr, TOLERANCE * dpr), stroke, fadeFill(ctx, box, ramp[1]));
    };
    draw(p);
    return { update: draw };
  }
</script>

<div class="wrap">
  <ul class="tree" bind:clientWidth={w} bind:clientHeight={h} aria-label="Charge per phase">
    {#each shown as s (s.key)}
      <li class={s.kind} style:left="{s.rect.x}px" style:top="{s.rect.y}px" style:width="{s.rect.w}px" style:height="{s.rect.h}px"
        style:--c={s.color ?? 'var(--cat-6)'} style:--px={s.px === LARGE ? 'var(--fs-block)' : 'var(--fs-block-small)'} title="{s.name}: {pct(s.share)} % of the charge, {s.detail}">
        {#if lined(s)}
          <canvas use:line={{ t: traces[s.key], w: s.rect.w, h: room(s), peak, theme: theme.resolved }} style:height="{room(s)}px" aria-hidden="true"></canvas>
        {/if}
        {#if s.kind !== 'none'}
          <span class="name">{s.name}</span>
          {#if session.how === 'wakes'}<span class="pct">{pct(s.share)}{' '}<small>%</small></span>{/if}
          {#if numbers(s.key).length}<span class="nums" aria-hidden="true">{#each numbers(s.key) as f (f.key)}<i>{f.n}</i>{/each}</span>{/if}
          <span class={s.kind === 'big' ? 'detail' : 'sr-only'}>{s.detail}</span>
        {:else}<span class="sr-only">{s.name}: {pct(s.share)} %, {s.detail}</span>{/if}
      </li>
    {/each}
  </ul>
  <!-- always there, also empty: the blocks don't change size with it -->
  <p class="under">{#if session.how === 'whole'}{#if session.profile}No complete wake in this recording, so it isn't split into phases. <a href={phasesHref}>Check the phase rules</a>{:else}Which phase uses the most? <a href={phasesHref}>Set phase rules</a> and this splits into a block per phase.{/if}{:else if unnamed.length}Too small for a name: {unnamed.map((b) => `${b.name} ${pct(b.share)} %`).join(', ')}{/if}</p>
  {#if session.findings.length}
    <div class="finds">
      {#if findings.length}
        <ul aria-label="Findings">
          {#each findings as f (f.key)}<li><a href={findingHref(session, f)}><i>{f.n}</i><span>{#each sentence(f) as p, i (i)}{#if p.strong}<b>{p.text}</b>{:else}{p.text}{/if}{/each}{f.kind === 'phase' && option > 0 ? ', as measured' : ''}</span></a></li>{/each}
        </ul>
      {/if}
      {#if session.findings.length > findings.length}<a class="all" href={sessionHref(session)}>{session.findings.length === 1 ? 'A finding' : `All ${session.findings.length} findings`} in #{session.id}</a>{/if}
    </div>
  {/if}
</div>

<style>
  .wrap { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
  /* --tree: what the page gives it at least (OverviewTab) */
  .tree { position: relative; flex: 1 1 var(--tree, 470px); min-height: var(--tree, 470px); margin: 0; padding: 0; list-style: none; }
  .tree li { position: absolute; overflow: hidden; border-radius: 6px; background: color-mix(in srgb, var(--c) var(--block-mix), var(--panel)); font-family: var(--display); font-weight: 600; line-height: 1.2; }
  canvas { position: absolute; left: 0; bottom: 0; width: 100%; }
  .name, .pct, .detail, .nums { position: relative; }
  .pct { font-variant-numeric: tabular-nums; white-space: nowrap; }
  small { font-size: 0.45em; color: var(--muted); }
  .big { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-content: start; gap: 4px 16px; padding: calc(var(--px) * 0.4) calc(var(--px) * 0.5); }
  .big .name, .big .pct { font-size: var(--px); letter-spacing: -0.02em; white-space: nowrap; }
  .big .detail { grid-area: 2 / 1 / 3 / -1; justify-self: end; text-align: right; font-family: var(--font); font-weight: 400; font-size: var(--fs-body); color: color-mix(in srgb, var(--text) 78%, transparent); }
  .small { display: flex; flex-direction: column; padding: 9px; font-size: var(--fs-body); }
  .small .pct { font-size: var(--fs-number); }
  .small small, .row small { font-size: var(--fs-caption); color: inherit; }
  .row { display: flex; align-items: center; gap: 6px; padding: 0 9px; font-size: var(--fs-body); white-space: nowrap; }
  i { flex: none; display: inline-grid; place-items: center; width: 22px; height: 22px; border: 1.5px solid var(--text); border-radius: 50%; font-family: var(--font); font-style: normal; font-size: var(--fs-small); font-weight: 600; line-height: 1; font-variant-numeric: tabular-nums; }
  .nums { display: flex; flex-wrap: wrap; gap: 4px; }
  .nums i { background: color-mix(in srgb, var(--panel) 70%, transparent); }
  .big .nums { grid-area: 2 / 1 / 3 / 2; align-self: center; }
  .small .nums { margin-top: 2px; }
  .row .nums { flex-wrap: nowrap; }
  .finds { display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-body); line-height: 1.45; }
  .finds ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 340px), 1fr)); gap: 2px 20px; margin: 0; padding: 0; list-style: none; }
  .finds li a { display: grid; grid-template-columns: 22px minmax(0, 1fr); align-items: start; gap: 8px; padding: 3px 0; color: inherit; text-decoration: none; }
  .finds li a:hover span { text-decoration: underline; }
  .finds li span { padding-top: 1px; overflow-wrap: anywhere; }
  .finds b { font-weight: 600; }
  .all { align-self: flex-start; }
  @media (pointer: coarse) { .finds li a, .all { min-height: 44px; align-content: center; } .all { display: inline-flex; align-items: center; } }
  .under { margin: 0; min-height: 1.45em; font-size: var(--fs-body); line-height: 1.45; color: var(--muted); }
  @media (max-width: 720px) { .under { min-height: 2.9em; } }
</style>
