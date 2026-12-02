// Phase rules being edited: copies to edit, what's wrong with them, a rule from a log line.
import type { CycleType, Profile, Rule, SessionSummary } from './api';
import { splitLevel } from './format';
import { SAVED_COLORS } from './palette';

export type RuleSet = { rules: Rule[]; types: CycleType[]; wake: string };

/** A copy of a profile's rules to edit. */
export function rulesOf(p: Pick<Profile, 'rules' | 'types' | 'wake_pattern'> | null | undefined): RuleSet {
  return {
    rules: (p?.rules ?? []).map((r) => ({ ...r })),
    types: (p?.types ?? []).map((t) => ({ ...t, end: t.end ? { ...t.end } : null, must: [...t.must], exclude: [...t.exclude], woken_by: [...(t.woken_by ?? [])] })),
    wake: p?.wake_pattern ?? '',
  };
}

/** What the API gets to make a set of rules this one. */
export const toPatch = (s: RuleSet) => ({ rules: s.rules, types: s.types, wake_pattern: s.wake });

/** A regex as far as the browser can tell. The API's are Python's: flags at the start, (?P<name>…); the API has the
 *  last word when it's tried or saved. */
export function isRegex(p: string): boolean {
  try {
    new RegExp(p.replace(/^\(\?[aimsux]+\)/, '').replace(/\(\?P</g, '(?<'));
    return true;
  } catch {
    return false;
  }
}
/** The wake reason line: empty (the default), or a regex with the reason in brackets. */
export const wakeOk = (p: string) => !p || (isRegex(p) && /\((?!\?)/.test(p.replace(/\\./g, '')));
export const ruleOk = (r: Rule) => !!r.pattern && (r.match !== 'regex' || isRegex(r.pattern));

/** Why a set can't be saved ('' = it can). */
export function problemOf(s: RuleSet): string {
  const names = new Set<string>();
  for (const r of s.rules) {
    if (!r.name.trim()) return 'A phase needs a name';
    if (!r.pattern) return `Phase "${r.name}" needs the text of its log line`;
    if (!ruleOk(r)) return `Phase "${r.name}": that's not a regex`;
    names.add(r.name);
  }
  if (!wakeOk(s.wake)) return 'Fix the wake reason line';
  const seen = new Set<string>();
  for (const t of s.types) {
    const n = t.name.trim();
    if (!n) return 'A cycle type needs a name';
    if (seen.has(n)) return `Two cycle types are called "${n}"`;
    seen.add(n);
    if (!t.begin) return `Cycle type "${n}": pick the phase it begins at`;
    const used = [t.begin, ...t.must, ...t.exclude, ...(t.end ? [t.end.phase] : [])];
    const gone = used.find((u) => !names.has(u));
    if (gone) return `Cycle type "${n}" uses "${gone}", which isn't a phase any more`;
  }
  return '';
}

/** A colour the rules don't use yet. */
export function freeColor(rules: Rule[]): string {
  const used = new Set(rules.map((r) => r.color));
  return SAVED_COLORS.find((c) => !used.has(c)) ?? SAVED_COLORS[rules.length % SAVED_COLORS.length];
}

/** A rule that finds a log line like this one (its numbers may differ); without a colour yet. */
export function ruleOf(text: string): Rule {
  const msg = splitLevel(text).msg.trim();
  const words = msg.replace(/[^A-Za-z ]+/g, ' ').trim().split(/\s+/).slice(0, 3).join(' ');
  return /\d/.test(msg)
    ? { name: words || 'New phase', color: '', match: 'regex', pattern: msg.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\d+/g, '\\d+'), snap: false }
    : { name: words || 'New phase', color: '', match: 'contains', pattern: msg, snap: false };
}

/** "Boot → Measure → Sleep" */
export const phaseText = (p: { rules: Rule[] }) => p.rules.map((r) => r.name).join(' → ');
export const sessionsText = (n: number) => `${n} session${n === 1 ? '' : 's'}`;
/** The newest session read with a set of rules, else null. */
export const newestOf = (sessions: SessionSummary[], profile: number) => sessions.find((s) => s.profile_id === profile) ?? null;
