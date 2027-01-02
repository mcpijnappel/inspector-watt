// Findings: the sentences for what stands out in a session (GET /api/sessions/{id}/findings), and where they stand on the
// line. They say what was measured, never why. The app's own are numbers from the api; people's are their sentence.
import { dayWords, pct } from './days.ts';
import { fmtAmps, fmtCharge, fmtSessionTime, fmtSpan, plural } from './format.ts';

type Base = {
  /** Its number in the session (1 …); the first is the one the sessions list shows. Hidden ones have none. */
  n?: number;
  /** What it is in this session: for hiding it, and for links. */
  key: string;
  /** The phase it belongs to, as an index in the phase rules; null: none. */
  rule: number | null;
  /** Where it is, in session seconds. end_t null: a moment. */
  t: number;
  end_t: number | null;
  /** Every time it happened (the first 500). Not on the Overview and in the list. */
  times?: number[];
};
export type OwnFinding = Base & { kind: 'own'; id: number; author: string; text: string; mean_a: number | null; charge_c: number | null; created_at: string; updated_at: string };
export type ResetsFinding = Base & { kind: 'resets'; count: number; groups: { label: string; count: number; explanation: string | null; panic: string | null }[] };
export type PhaseFinding = Base & { kind: 'phase'; share: number; charge_c: number; duration_s: number; mean_a: number | null; in_wakes: number; wakes: number };
export type WarningFinding = Base & { kind: 'warning'; level: 'W' | 'E'; message: string; count: number; in_wakes: number | null; wakes: number | null };
export type SleepFinding = Base & { kind: 'sleep'; sleep_a: number; other_a: number; change: number; voltage_mv: number | null;
  other: { id: number; name: string; started_at: string; voltage_mv: number | null } };
export type Finding = OwnFinding | ResetsFinding | PhaseFinding | WarningFinding | SleepFinding;
export type Findings = {
  findings: Finding[];
  hidden: Finding[];
  /** More warnings and errors that came often. */
  others: { messages: number; times: number };
  /** Complete wakes with their charge. */
  wakes: number;
  /** It has phase rules. */
  rules: boolean;
};

/** A sentence in parts: the number in it is set bold. */
export type Part = { text: string; strong?: boolean };

const times = (n: number) => (n === 1 ? 'once' : n === 2 ? 'twice' : `${n} times`);
/** 2.40 s: how long it usually takes, so no milliseconds from a second on. */
const about = (s: number) => (s >= 1 && s < 60 ? `${s.toPrecision(3)} s` : fmtSpan(s));

export function sentence(f: Finding): Part[] {
  switch (f.kind) {
    case 'own': return [{ text: f.text }];
    case 'resets': return [{ text: plural(f.count, 'unexpected reset'), strong: true }, { text: resetKinds(f) }];
    case 'phase': return [{ text: `${f.key.slice('phase:'.length)} takes ` }, { text: `${pct(f.share)} %`, strong: true }, { text: ' of the charge' }];
    case 'warning': return [{ text: `“${f.message}” came ` }, { text: times(f.count), strong: true }];
    case 'sleep': return [{ text: 'Sleep uses ' }, { text: fmtAmps(f.sleep_a), strong: true }, { text: `, ${changeWords(f.change)} than in #${f.other.id}` }];
  }
}

/** ": brownout", ", all software", ": 4 software, 2 brownout". */
function resetKinds(f: ResetsFinding): string {
  const n = new Map<string, number>();
  for (const g of f.groups) {
    const kind = g.label.replace(/ reset$/, '');
    n.set(kind, (n.get(kind) ?? 0) + g.count);
  }
  const kinds = [...n];
  if (kinds.length === 1) return f.count === 1 ? `: ${kinds[0][0]}` : `, all ${kinds[0][0]}`;
  return `: ${kinds.map(([k, c]) => `${c} ${k}`).join(', ')}`;
}

export function changeWords(change: number): string {
  return change < 0 ? `${Math.round(-change * 100)} % less` : `${Math.round(change * 100)} % more`;
}

export const findingText = (f: Finding | null | undefined): string => (f ? sentence(f).map((p) => p.text).join('') : '');

/** The line under the sentence. phase: what the phase it belongs to is called. current: the session has current. */
export function detail(f: Finding, phase: string | undefined, current = true, now?: Date): string {
  const inPhase = phase ? `in ${phase}` : null;
  const words = ((): (string | null)[] => {
    switch (f.kind) {
      case 'own': {
        const d = f.end_t! - f.t;
        return [`${fmtSessionTime(f.t, Math.max(d, current ? 0 : 0.5))}, ${fmtSpan(d)}`, f.mean_a != null ? `${fmtAmps(f.mean_a)} on average, ${fmtCharge(f.charge_c)}` : null, inPhase];
      }
      case 'resets': {
        const why = f.groups.find((g) => g.panic || g.explanation);
        // the most frequent line, and for how many it holds when it isn't all of them
        const of = why && why.count < f.count ? `${why.count} of ${f.count} ` : '';
        return [why ? `${of}after “${short(why.panic ?? why.explanation ?? '')}”` : null, inPhase];
      }
      case 'phase': return [`${fmtCharge(f.charge_c)} per wake, ${about(f.duration_s)}`, f.in_wakes < f.wakes ? `in ${f.in_wakes} of ${f.wakes} wakes` : `over ${plural(f.wakes, 'wake')}`];
      case 'warning': return [f.level === 'E' ? 'error' : 'warning', f.wakes ? `in ${f.in_wakes} of ${f.wakes} wakes` : null, inPhase];
      case 'sleep': {
        const v = f.voltage_mv != null && f.other.voltage_mv != null && f.voltage_mv !== f.other.voltage_mv ? `at ${f.voltage_mv / 1000} V, that one at ${f.other.voltage_mv / 1000} V` : null;
        return [`${fmtAmps(f.other_a)} in “${short(f.other.name, 40)}”, ${dayWords(f.other.started_at, now)}`, v];
      }
    }
  })();
  const said = words.filter((w) => w).join(' · ');
  return said.charAt(0).toUpperCase() + said.slice(1);
}

const short = (s: string, n = 80) => (s.length > n ? `${s.slice(0, n - 1).trimEnd()}…` : s);

/** What it says when nothing was found. */
export function nothing(r: Findings, s: { running: boolean; current: boolean; lines: number }): string {
  if (s.running) return 'Nothing yet. The app keeps looking while it records.';
  const looked = [s.lines ? 'no unexpected resets, no warning or error that came three times' : 'it has no log'];
  if (!s.current) looked.push('no current to compare');
  else if (!r.rules) looked.push('no phase rules to split the charge with');
  else if (!r.wakes) looked.push('no complete wake to split the charge of');
  return `The app found nothing: ${looked.join(', ')}.`;
}

export const othersWords = (o: Findings['others']) => (o.messages ? `${plural(o.messages, 'other message')} came three times or more, ${o.times} times together.` : '');

// where they stand on the line ---------------------------------------------------------------------------------

export type Place = { a: number; b: number };

/** The part of the session it's about; `k`: which of its times. */
export function placeOf(f: Finding, k = 0): Place {
  if (f.end_t != null) return { a: f.t, b: f.end_t };
  const t = f.times?.[k] ?? f.t;
  return { a: t, b: t };
}

/** What to show for it: some room on both sides; for a moment what came before it, mostly. */
export function viewOf(p: Place, duration: number): Place {
  const d = p.b - p.a;
  const [before, after] = d > 0 ? [Math.max(0.05, d * 0.15), Math.max(0.05, d * 0.15)] : [3, 1];
  return { a: Math.max(0, p.a - before), b: Math.min(duration, p.b + after) };
}

/** It can be seen as it is: all of it is in view, and not as thin as a hair. */
export const inView = (p: Place, view: Place): boolean => p.a >= view.a && p.b <= view.b && (p.b - p.a >= (view.b - view.a) / 100 || (p.a === p.b && view.b - view.a <= 60));

/** Where its pin stands in a view: its start, for something that came often the first time in view; null: none of it is. */
export function pinAt(f: Finding, view: Place): number | null {
  if (f.end_t != null) return f.end_t >= view.a && f.t <= view.b ? Math.max(view.a, f.t) : null;
  return (f.times ?? [f.t]).find((t) => t >= view.a && t <= view.b) ?? null;
}

/** Pins next to each other instead of on top: x of their centres, at least `apart`, inside 0 … width. In the order given. */
export function spread(xs: number[], width: number, apart: number): number[] {
  const order = xs.map((x, i) => ({ x, i })).sort((p, q) => p.x - q.x || p.i - q.i);
  const out: number[] = Array(xs.length);
  let min = apart / 2;
  const at = order.map((o) => (min = Math.max(o.x, min) + apart) - apart);
  let max = width - apart / 2;
  for (let k = at.length - 1; k >= 0; k--) {
    at[k] = Math.max(Math.min(at[k], max), 0);
    max = at[k] - apart;
    out[order[k].i] = at[k];
  }
  return out;
}
