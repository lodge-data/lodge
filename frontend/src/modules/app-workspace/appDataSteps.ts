import { defineText, type LocalizedText } from "@/lib/i18n";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { AppDataOrigin } from "./appData";

/** What a step in a source chain is, in words a non-engineer reads. */
const STEP_WORDS: Record<string, LocalizedText> = {
  connector: defineText("Connection: syncs data in from another system"),
  spreadsheet_workspace: defineText("Lodge sheet: people edit these rows"),
  transform: defineText("Transform: reshapes or combines tables"),
  workflow_automation: defineText("Pipeline: runs steps on a schedule"),
  datatable: defineText("Table: holds rows of data"),
  document: defineText("Document: data read from its text"),
  file: defineText("File: an uploaded file"),
  published_dataset: defineText("Shared dataset from another project"),
};

export function stepWords(kind: string): LocalizedText {
  return STEP_WORDS[kind] ?? getAssetKindMeta(kind).displayName;
}

/**
 * The steps at one distance from the table. Steps that share a kind, name and
 * detail form one group, so hundreds of copies read as one counted entry.
 */
interface StepLevel {
  depth: number;
  groups: AppDataOrigin[][];
}

/** The steps of one source chain, farthest from the app first. */
export function stepLevels(origins: AppDataOrigin[]): StepLevel[] {
  const byDepth = new Map<number, Map<string, AppDataOrigin[]>>();
  for (const origin of origins) {
    let groups = byDepth.get(origin.depth);
    if (!groups) {
      groups = new Map();
      byDepth.set(origin.depth, groups);
    }
    const key = JSON.stringify([origin.kind, origin.name, origin.detail]);
    const group = groups.get(key);
    if (group) group.push(origin);
    else groups.set(key, [origin]);
  }
  return [...byDepth.entries()]
    .sort(([left], [right]) => right - left)
    .map(([depth, groups]) => ({ depth, groups: [...groups.values()] }));
}

/** The heading over a level: where the chain starts, then each step down. */
export function levelHeading(index: number, depth: number): LocalizedText {
  if (index === 0) return defineText("Starts in");
  if (depth === 1) return defineText("Then feeds the table");
  return defineText("Then passes through");
}

/**
 * The names of what an origin feeds, when that is not simply the next step
 * down: the mapped table is named by the chain itself.
 */
export function feedNames(
  origin: AppDataOrigin,
  byId: ReadonlyMap<string, AppDataOrigin>,
  tableId: string | null,
): string[] {
  return origin.feeds
    .filter((id) => id !== tableId)
    .map((id) => byId.get(id)?.name)
    .filter((name): name is string => Boolean(name));
}
