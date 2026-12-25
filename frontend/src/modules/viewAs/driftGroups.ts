import type { Confirming, Drifted } from "./checksApi";

export type Listed = Drifted & Partial<Pick<Confirming<Drifted>, "first_seen">>;

export interface DriftGroup {
  key: string;
  group: string;
  gained: string[];
  lost: string[];
  items: Listed[];
}

/** Personas whose access moved the same way, on the same records, read as one change. */
export function groupDrift(items: Listed[]): DriftGroup[] {
  const groups = new Map<string, DriftGroup>();
  for (const item of items) {
    const gained = [...item.gained].sort();
    const lost = [...item.lost].sort();
    const key = `${item.group}|${gained.join(",")}|${lost.join(",")}`;
    const found = groups.get(key);
    if (found) found.items.push(item);
    else
      groups.set(key, { key, group: item.group, gained, lost, items: [item] });
  }
  return [...groups.values()].sort(
    (a, b) => b.items.length - a.items.length || a.key.localeCompare(b.key),
  );
}

export function firstSeen(items: Listed[]): string | undefined {
  return items
    .map((item) => item.first_seen)
    .filter((value): value is string => Boolean(value))
    .sort()[0];
}
