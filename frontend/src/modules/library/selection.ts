import type { LibraryItem } from "./api";
import type { LibraryTransfer } from "./types";

export const itemKey = (item: Pick<LibraryItem, "type" | "id">) =>
  `${item.type}:${item.id}`;

export function selectItem(
  items: LibraryItem[],
  selected: Set<string>,
  anchor: string | null,
  target: string,
  range: boolean,
  additive: boolean,
): { selected: Set<string>; anchor: string } {
  if (range && anchor) {
    const start = items.findIndex((item) => itemKey(item) === anchor);
    const end = items.findIndex((item) => itemKey(item) === target);
    if (start >= 0 && end >= 0) {
      const next = additive ? new Set(selected) : new Set<string>();
      for (
        let index = Math.min(start, end);
        index <= Math.max(start, end);
        index++
      ) {
        next.add(itemKey(items[index]));
      }
      return { selected: next, anchor };
    }
  }
  if (!additive) return { selected: new Set([target]), anchor: target };
  const next = new Set(selected);
  if (next.has(target)) next.delete(target);
  else next.add(target);
  return { selected: next, anchor: target };
}

/** Whether every selected item supports a complete transfer, as its listing declared. */
export const supportsTransfer = (
  items: Pick<LibraryItem, "transfers">[],
  transfer: LibraryTransfer,
) =>
  items.length > 0 && items.every((item) => item.transfers.includes(transfer));
