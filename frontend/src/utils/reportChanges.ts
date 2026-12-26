import type { Look, Report } from '../types/report';

type Pair<T = unknown> = [before: T, after: T];

/** What one chat turn changed. Worked out by the backend from the settings, not from what the AI said. */
export interface ReportChanges {
  report: { title?: Pair<string>; intro?: Pair<string> };
  looks: Record<string, Partial<Record<keyof Look, Pair>>>;
  order: Pair<string[]> | null;
  lines: string[];
  refused: string[];
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** Apply the changes, or undo them. Undo leaves alone anything that has been edited since. */
export function applyChanges(report: Report, changes: ReportChanges, undo = false): Report {
  const pick = <T,>(now: T, [before, after]: Pair<T>): T => (!undo ? after : same(now, after) ? before : now);

  const blocks = report.blocks.map((block) => {
    const pairs = Object.entries(changes.looks[block.look.id] ?? {}) as Array<[keyof Look, Pair]>;
    if (!pairs.length) return block;
    const look = Object.fromEntries(pairs.map(([key, pair]) => [key, pick(block.look[key] as unknown, pair)]));
    return { ...block, look: { ...block.look, ...look } };
  });

  let ordered = blocks;
  if (changes.order) {
    const now = blocks.map((b) => b.look.id);
    const wanted = pick(now, changes.order);
    ordered = wanted.map((id) => blocks[now.indexOf(id)]).filter(Boolean);
  }
  return {
    ...report,
    title: changes.report.title ? pick(report.title, changes.report.title) : report.title,
    intro: changes.report.intro ? pick(report.intro, changes.report.intro) : report.intro,
    blocks: ordered,
  };
}
