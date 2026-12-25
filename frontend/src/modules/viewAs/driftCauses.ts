import type { DriftCause, DriftExplanation } from "./checksApi";
import type { DriftGroup, Listed } from "./driftGroups";

/** One cause line of a block, and the personas it explains the move for. */
export interface CauseLine {
  key: string;
  /** Null when nothing recorded explains it; undefined on checks run before causes were recorded. */
  cause: DriftCause | null | undefined;
  personas: string[];
  /** Each record's own line under this cause: one sync run removes a different link per row. */
  byRecord: Record<string, DriftCause>;
}

/** Records of one change that moved the same way for the same recorded reason. */
export interface CauseBlock {
  key: string;
  opens: boolean;
  lines: CauseLine[];
  records: string[];
  /** The earliest moment the explainer looked from, for "nothing recorded" lines. */
  checkedSince: string | null;
  /** Set when that window starts before Lodge kept this evidence. */
  recordedFrom: string | null;
}

/** Gained reads as a warning, lost as a danger, everywhere a drift shows. */
export function driftTone(opens: boolean): "warn" | "danger" {
  return opens ? "warn" : "danger";
}

const NOTHING = "nothing";
const UNEXPLAINED = "unexplained";

function lineKey(explanation: DriftExplanation | undefined): string {
  if (!explanation) return UNEXPLAINED;
  return explanation.cause?.group ?? NOTHING;
}

function rank(block: CauseBlock): number {
  if (block.lines.some((line) => line.key === UNEXPLAINED)) return 2;
  if (block.lines.some((line) => line.key === NOTHING)) return 1;
  return 0;
}

function earliest(
  a: string | null,
  b: string | null | undefined,
): string | null {
  if (!b) return a;
  if (!a) return b;
  return a < b ? a : b;
}

function addRecord(
  blocks: Map<string, CauseBlock>,
  id: string,
  opens: boolean,
  items: Listed[],
) {
  const lines = new Map<string, CauseLine>();
  let checkedSince: string | null = null;
  let recordedFrom: string | null = null;
  for (const item of items) {
    const explanation = item.explanations?.[id];
    const key = lineKey(explanation);
    const line = lines.get(key);
    if (line) line.personas.push(item.persona);
    else
      lines.set(key, {
        key,
        cause: explanation ? explanation.cause : undefined,
        personas: [item.persona],
        byRecord: explanation?.cause ? { [id]: explanation.cause } : {},
      });
    checkedSince = earliest(checkedSince, explanation?.checked_since);
    recordedFrom = earliest(recordedFrom, explanation?.recorded_from);
  }
  const sorted = [...lines.values()].sort((a, b) => a.key.localeCompare(b.key));
  const key = `${opens}|${sorted.map((line) => line.key).join("+")}`;
  const block = blocks.get(key);
  if (block) {
    block.records.push(id);
    for (const line of sorted) {
      const shared = block.lines.find((known) => known.key === line.key);
      if (shared) Object.assign(shared.byRecord, line.byRecord);
    }
    block.checkedSince = earliest(block.checkedSince, checkedSince);
    block.recordedFrom = earliest(block.recordedFrom, recordedFrom);
    return;
  }
  blocks.set(key, {
    key,
    opens,
    lines: sorted,
    records: [id],
    checkedSince,
    recordedFrom,
  });
}

/**
 * A change's records grouped by what moved them: records whose personas name
 * the same recorded causes read as one block under those causes. Blocks with
 * a named cause come first, largest first; then what nothing recorded
 * explains; then records from checks run before causes were recorded.
 */
export function causeBlocks(change: DriftGroup): CauseBlock[] {
  const blocks = new Map<string, CauseBlock>();
  for (const id of change.lost) addRecord(blocks, id, false, change.items);
  for (const id of change.gained) addRecord(blocks, id, true, change.items);
  return [...blocks.values()].sort(
    (a, b) =>
      rank(a) - rank(b) ||
      Number(a.opens) - Number(b.opens) ||
      b.records.length - a.records.length ||
      a.key.localeCompare(b.key),
  );
}

/**
 * The line every record of the block shares, or null when the records'
 * own changes differ (a sync that removed a different link for each row).
 */
export function sharedCause(line: CauseLine): DriftCause | null {
  const causes = Object.values(line.byRecord);
  if (causes.length === 0) return null;
  const [first] = causes;
  return causes.every((cause) => cause.id === first.id) ? first : null;
}

/** How many distinct changes the line stands for: two records can lose access through one link. */
export function changeCount(line: CauseLine): number {
  return new Set(Object.values(line.byRecord).map((cause) => cause.id)).size;
}
