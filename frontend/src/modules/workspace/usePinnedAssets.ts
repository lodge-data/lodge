import { useCallback, useEffect, useState } from "react";

import {
  createPin,
  deletePin,
  listPinDescriptors,
  listPins,
  updatePinSortOrder,
} from "./api";
import type { AssetDescriptor, AssetKind, ProjectAssetPin } from "./api";
import { defineSourceText } from "@/lib/i18n";


interface PinSwapPlan {
  first: { kind: AssetKind; id: string; sort_order: number };
  second: { kind: AssetKind; id: string; sort_order: number };
}

/** Compute a two-step PATCH plan that swaps an asset with its
 * neighbor in the pin display order. Returns ``null`` when the move
 * is a no-op (asset not in the list, already at the boundary).
 *
 * Exported for the unit test that locks in the bug fix from the
 * /simplify review: the previous synthetic-arithmetic swap broke
 * the visible order for any project with three or more pins
 * because untouched neighbors kept their original ``sort_order``
 * values. Swapping real values from ``pins`` is the only correct
 * fix without an additional backend round-trip. */
export function computePinSwap(
  pins: ProjectAssetPin[],
  asset: { kind: AssetKind; id: string },
  direction: "up" | "down",
): PinSwapPlan | null {
  const ordered = [...pins].sort(
    (a, b) =>
      a.sort_order - b.sort_order || a.created_at.localeCompare(b.created_at),
  );
  const idx = ordered.findIndex(
    (p) => p.asset_kind === asset.kind && p.asset_id === asset.id,
  );
  if (idx === -1) return null;
  const swapIdx = direction === "up" ? idx - 1 : idx + 1;
  if (swapIdx < 0 || swapIdx >= ordered.length) return null;
  const a = ordered[idx];
  const b = ordered[swapIdx];
  // If two pins happen to share a sort_order (legacy data, race on
  // simultaneous creates), nudge the moving pin off the tie so the
  // swap actually changes the visible order.
  const tied = a.sort_order === b.sort_order;
  const aTarget = tied
    ? b.sort_order + (direction === "up" ? -1 : 1)
    : b.sort_order;
  const bTarget = a.sort_order;
  return {
    first: { kind: a.asset_kind, id: a.asset_id, sort_order: aTarget },
    second: { kind: b.asset_kind, id: b.asset_id, sort_order: bTarget },
  };
}

/** Reactive view over the project's pinned assets.
 *
 * Fetches the raw pin rows (carrying ``sort_order``) and the
 * materialized descriptor projection in parallel:
 *   - ``pinned`` (descriptors) is what the gallery renders, in pin
 *     display order. The endpoint silently drops pins to hard-deleted
 *     assets so the descriptor list is a strict subset of pin rows.
 *   - ``pins`` (raw rows) is what the reorder helper consults so it
 *     can swap real ``sort_order`` values rather than synthesizing
 *     positions that wouldn't survive the next refetch in a project
 *     with three or more pins.
 * Mutations refetch from the server because reorder shifts every
 * row's ``sort_order``. */
export function usePinnedAssets(
  projectId: string | undefined,
  {
    enabled = true,
    defer = false,
  }: { enabled?: boolean; defer?: boolean } = {},
) {
  const [pinned, setPinned] = useState<AssetDescriptor[]>([]);
  const [pins, setPins] = useState<ProjectAssetPin[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!projectId || !enabled) {
      setPinned([]);
      setPins([]);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const rawPins = await listPins(projectId);
      setPins(rawPins);
      if (rawPins.length === 0) {
        setPinned([]);
        return;
      }
      setPinned(await listPinDescriptors(projectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load pins"));
    } finally {
      setLoading(false);
    }
  }, [projectId, enabled]);

  useEffect(() => {
    if (!defer || !projectId || !enabled) {
      void refresh();
      return;
    }
    return scheduleIdleRefresh(refresh);
  }, [defer, enabled, projectId, refresh]);

  const isPinned = useCallback(
    (asset: { kind: AssetKind; id: string }) =>
      pinned.some((p) => p.kind === asset.kind && p.id === asset.id),
    [pinned],
  );

  const pin = useCallback(
    async (asset: { kind: AssetKind; id: string }) => {
      if (!projectId) return;
      try {
        await createPin(projectId, {
          asset_kind: asset.kind,
          asset_id: asset.id,
        });
        await refresh();
      } catch (err) {
        setError(err instanceof Error ? err.message : defineSourceText("Failed to pin asset"));
      }
    },
    [projectId, refresh],
  );

  const unpin = useCallback(
    async (asset: { kind: AssetKind; id: string }) => {
      if (!projectId) return;
      try {
        await deletePin(projectId, asset.kind, asset.id);
        await refresh();
      } catch (err) {
        setError(err instanceof Error ? err.message : defineSourceText("Failed to unpin asset"));
      }
    },
    [projectId, refresh],
  );

  /** Swap an asset with its neighbor in the pin display order. The
   * caller specifies the direction; the hook looks up both rows in
   * the raw pins list and exchanges their ``sort_order`` values so
   * untouched pins keep their existing positions and the final
   * order matches what the user clicked. */
  const move = useCallback(
    async (
      asset: { kind: AssetKind; id: string },
      direction: "up" | "down",
    ) => {
      if (!projectId) return;
      const swap = computePinSwap(pins, asset, direction);
      if (!swap) return;
      try {
        await updatePinSortOrder(
          projectId,
          swap.first.kind,
          swap.first.id,
          swap.first.sort_order,
        );
        await updatePinSortOrder(
          projectId,
          swap.second.kind,
          swap.second.id,
          swap.second.sort_order,
        );
        await refresh();
      } catch (err) {
        setError(err instanceof Error ? err.message : defineSourceText("Failed to reorder pin"));
      }
    },
    [projectId, pins, refresh],
  );

  return {
    pinned,
    pins,
    loading,
    error,
    isPinned,
    pin,
    unpin,
    move,
    refresh,
  };
}

function scheduleIdleRefresh(refresh: () => Promise<void>) {
  let cancelled = false;
  const run = () => {
    if (!cancelled) void refresh();
  };
  const win = window as unknown as {
    requestIdleCallback?: (
      callback: () => void,
      options?: { timeout: number },
    ) => number;
    cancelIdleCallback?: (handle: number) => void;
  };
  let idleHandle: number | null = null;
  const handle = window.setTimeout(() => {
    if (cancelled) return;
    if (win.requestIdleCallback && win.cancelIdleCallback) {
      idleHandle = win.requestIdleCallback(run, { timeout: 1500 });
      return;
    }
    run();
  }, 250);
  return () => {
    cancelled = true;
    window.clearTimeout(handle);
    if (idleHandle !== null) win.cancelIdleCallback?.(idleHandle);
  };
}
