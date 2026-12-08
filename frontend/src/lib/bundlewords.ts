// What export and import of a recording say (api bundle.py, docs/bundle.md).

export type ImportBoard = { project: string; scratch?: boolean; revision: string | null; controller: string | null };

export type ImportResult = {
  id: number;
  name: string;
  /** matched: same project, revision and board here; scratch: under Scratch (missing says which name wasn't here) */
  placed: 'matched' | 'scratch';
  missing?: 'project' | 'revision' | 'board' | null;
  board: ImportBoard | null;
  project_id: number | null;
  project_name: string | null;
  revision_name: string | null;
  controller_name: string | null;
};

/** Why Export and Import can't start now. */
export const WHILE_RECORDING = 'Stop the recording first: export and import wait while it runs';

/** Where the imported recording went, in one sentence. */
export function placedText(r: ImportResult): string {
  const name = `“${r.name}”`;
  const here = [r.project_name, r.revision_name !== r.project_name ? r.revision_name : null, r.controller_name].filter(Boolean).join(' › ');
  if (r.placed === 'matched') return `${name} is in ${here}.`;
  const b = r.board;
  if (!b || b.scratch || !r.missing) return `${name} is in Scratch${b?.scratch ? ', as it was' : ''}.`;
  const what = r.missing === 'project' ? `no project “${b.project}”`
    : r.missing === 'revision' ? `no revision “${b.revision}” in ${b.project}`
    : `no board “${b.controller}” in ${b.project} › ${b.revision}`;
  return `${name} is in Scratch: there's ${what} here. Move it from its page once there is.`;
}

/** "340 of 702 MB" (both in the larger one's unit). */
export function sentText(sent: number, total: number): string {
  const mb = total >= 1e9 ? 1e9 : 1e6;
  const unit = mb === 1e9 ? 'GB' : 'MB';
  const f = (x: number) => (mb === 1e9 || x / mb < 10 ? (x / mb).toFixed(1) : Math.round(x / mb).toString());
  return `${f(sent)} of ${f(total)} ${unit}`;
}
