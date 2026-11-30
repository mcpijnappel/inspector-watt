// Phase rules edited but not saved, by profile id, so opening another tab of the project doesn't lose them. from: the
// rules they started from (they're dropped when those changed meanwhile). Gone with the page.
export const drafts = new Map<number, { set: string; from: string }>();
