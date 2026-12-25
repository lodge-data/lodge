import { useVirtualizer } from "@tanstack/react-virtual";
import type { RefObject } from "react";

/**
 * Row virtualization for plain `<table>` bodies (the admin ontology tables),
 * following the workspace VirtualAssetList pattern: only the visible window
 * of rows is mounted, with spacer rows carrying the scroll height. Rows may
 * self-measure (`measureElement` on each `<tr>` with `data-index`), so
 * variable-height rows such as running stage strips stay accurate.
 */
export function useVirtualTableRows({
  containerRef,
  count,
  estimateRowHeight,
  overscan = 10,
}: {
  containerRef: RefObject<HTMLElement | null>;
  count: number;
  estimateRowHeight: number;
  overscan?: number;
}) {
  // TanStack Virtual intentionally returns function-bearing objects; callers
  // consume them directly and do not pass them into memoized code.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer({
    count,
    getScrollElement: () => containerRef.current,
    estimateSize: () => estimateRowHeight,
    overscan,
  });
  const virtualItems = virtualizer.getVirtualItems();
  const paddingTop = virtualItems.length > 0 ? virtualItems[0].start : 0;
  const paddingBottom =
    virtualItems.length > 0
      ? virtualizer.getTotalSize() - virtualItems[virtualItems.length - 1].end
      : 0;
  return {
    virtualItems,
    paddingTop,
    paddingBottom,
    measureElement: virtualizer.measureElement,
  };
}
