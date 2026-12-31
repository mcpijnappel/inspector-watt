export type ChartCursor = { x: number; title: string; text: string } | null;
/** A rule being created from a log line, inserted at position insertAt. */
export type DraftRule = { rule: import('./api').Rule; insertAt: number };

/** One line of a compare chart (x = seconds on the shared axis). */
export type Series = { x: number[]; y: (number | null)[] };

/** A coloured time band drawn behind the chart (phases). label: what it is, for the timeline strip. */
export type ChartBand = { a: number; b: number; color: string; label?: string };

/** One row of the timeline strip: phases as spans, or log lines as ticks (gaps: where lines were lost). color: a token
 *  for its label, tick: one for its ticks (the accent). */
export type StripRow = { label: string; spans?: ChartBand[]; ticks?: number[]; gaps?: import('./loggaps').GapSpan[]; color?: string; tick?: string };

/** A log line on the chart: a thin grey line from the current down, in its level's colour for a warning or an error. */
export type ChartMark = { x: number; tone?: 'E' | 'W' | '' };
