import type {
  ConnectorSkippedItem,
  ConnectorSyncSummary,
  ConnectorSyncWarning,
} from "@/api/types";

/** The well-formed warnings in a connection's last sync summary. */
export function syncWarnings(
  summary: ConnectorSyncSummary | null | undefined,
): ConnectorSyncWarning[] {
  const warnings: unknown = summary?.warnings;
  if (!Array.isArray(warnings)) return [];
  return warnings.filter(
    (warning): warning is ConnectorSyncWarning =>
      typeof warning === "object" &&
      warning !== null &&
      typeof (warning as ConnectorSyncWarning).code === "string" &&
      typeof (warning as ConnectorSyncWarning).message === "string" &&
      (warning as ConnectorSyncWarning).message.trim() !== "",
  );
}

/** The code a source gives each chosen item it skipped. */
export const SKIPPED_ITEM_WARNING = "configured_item_unreadable";

/** A switch of provider account on the login a connection reads through. */
export interface LoginChange {
  /** The account the login reads as now. */
  now: string;
  /** The account it read as before the switch. */
  before: string;
}

/** Skipped items shown together under one sentence. */
export interface SkippedGroup {
  /** Whether a switch of account explains them. */
  lostToSwitch: boolean;
  kind: string;
  /** The account the items were refused to, when the source named it. */
  login: string | null;
  /** The reasons the source gave, once each. */
  reasons: string[];
  /** How people know each item. */
  names: string[];
}

function wellFormedSkipped(summary: ConnectorSyncSummary | null | undefined): ConnectorSkippedItem[] {
  const items: unknown = summary?.skipped_items;
  if (!Array.isArray(items)) return [];
  return items.filter(
    (item): item is ConnectorSkippedItem =>
      typeof item === "object" &&
      item !== null &&
      typeof (item as ConnectorSkippedItem).kind === "string" &&
      typeof (item as ConnectorSkippedItem).item === "string",
  );
}

function sameAccount(a: string | null | undefined, b: string | null | undefined): boolean {
  return Boolean(a && b && a.toLowerCase() === b.toLowerCase());
}

/**
 * The last sync's notes, with its skipped items collapsed into groups: one for
 * the items a switch of account lost, one per account and kind for the rest.
 * A wall of "Skipped file X" lines becomes one sentence and a list to expand.
 */
export function groupedSyncWarnings(
  summary: ConnectorSyncSummary | null | undefined,
  change: LoginChange | null,
): { groups: SkippedGroup[]; others: ConnectorSyncWarning[] } {
  const warnings = syncWarnings(summary);
  const skipped = wellFormedSkipped(summary);
  if (skipped.length === 0) return { groups: [], others: warnings };
  const groups = new Map<string, SkippedGroup>();
  for (const item of skipped) {
    const lostToSwitch = change !== null && sameAccount(item.login, change.now);
    const login = item.login || null;
    const key = `${lostToSwitch}|${(login ?? "").toLowerCase()}|${item.kind}`;
    let group = groups.get(key);
    if (!group) {
      group = { lostToSwitch, kind: item.kind, login, reasons: [], names: [] };
      groups.set(key, group);
    }
    if (item.reason && !group.reasons.includes(item.reason)) group.reasons.push(item.reason);
    group.names.push(item.label || item.item);
  }
  return {
    // Items lost to a switch come first: they have the clearest fix.
    groups: [...groups.values()].sort((a, b) => Number(b.lostToSwitch) - Number(a.lostToSwitch)),
    others: warnings.filter((warning) => warning.code !== SKIPPED_ITEM_WARNING),
  };
}
