import { defineSourceText as i18nT } from "@/lib/i18n";
import type { SavedRule, SharedItem } from "./api";

/** How the Rules list names a shared item, including one the reader can't open. */
export const sharedItemTitle = (item: SharedItem) =>
  item.name
    ? `${item.name} (${item.kind_label})`
    : i18nT("A {kind} you can't open", { kind: item.kind_label.toLowerCase() });

/** One list group per shared item, titled by the item: named items in title
 * order, then items the reader can't open, which have no name to sort by. */
export function sharedGroups(rules: SavedRule[]) {
  const byItem = new Map<
    string,
    { key: string; title: string; hidden: boolean; items: SavedRule[] }
  >();
  for (const rule of rules) {
    const item = rule.shared_item;
    if (!item) continue;
    const key = `${item.kind}:${item.id}`;
    const group = byItem.get(key) ?? {
      key,
      hidden: item.name === null,
      title: i18nT("Shared: {item}", { item: sharedItemTitle(item) }),
      items: [],
    };
    group.items.push(rule);
    byItem.set(key, group);
  }
  return [...byItem.values()].sort(
    (a, b) =>
      Number(a.hidden) - Number(b.hidden) || a.title.localeCompare(b.title),
  );
}
