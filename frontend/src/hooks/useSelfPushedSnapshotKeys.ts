import { useCallback, useMemo, useRef } from "react";

/**
 * Echo-cancellation primitive for components that push snapshots up
 * to a parent and then receive them back via a prop. Without this,
 * the round-trip looks identical to a genuine "external state
 * arrived" event (arrow-back, agent open_workspace) and any rehydrate
 * effect re-applies our own just-pushed state on top of more-recent
 * local edits — see the network-workspace bug where the second click
 * on a node took two clicks because the first click's snapshot
 * round-trip replayed the OLD selection.
 *
 * The hook is shape-agnostic. Callers turn their snapshot into a
 * stable string key (e.g. ``stableStringify(snapshot)``) and call
 * ``markPushed`` whenever they push. On the receive side they call
 * either ``isPushed`` (peek) or ``consumePushed`` (peek + remove)
 * depending on whether the same incoming key should match again.
 *
 * Bounded ring: ``cap`` defaults to 32 so a long churny session
 * (or a parent that de-dupes identical snapshots and never round-
 * trips them) doesn't grow the set unboundedly.
 */

const DEFAULT_CAP = 32;

export interface SelfPushedSnapshotKeys {
  /** Mark a key as just-pushed. Bounded ring; oldest entry evicts
   *  when over capacity. */
  markPushed: (key: string) => void;
  /** True if the key is in the recent-pushed ring. Does NOT consume. */
  isPushed: (key: string) => boolean;
  /** True if the key is in the ring, AND removes it. Use when an
   *  echo should match exactly once — subsequent identical incoming
   *  keys are treated as fresh external events. */
  consumePushed: (key: string) => boolean;
}

export function useSelfPushedSnapshotKeys(
  cap: number = DEFAULT_CAP,
): SelfPushedSnapshotKeys {
  const ref = useRef<Set<string>>(new Set());

  const markPushed = useCallback(
    (key: string) => {
      const set = ref.current;
      set.add(key);
      if (set.size > cap) {
        // ``Set`` iteration is insertion order; oldest is the first.
        const oldest = set.values().next().value;
        if (oldest !== undefined) set.delete(oldest);
      }
    },
    [cap],
  );

  const isPushed = useCallback((key: string) => ref.current.has(key), []);

  const consumePushed = useCallback((key: string) => {
    const set = ref.current;
    if (set.has(key)) {
      set.delete(key);
      return true;
    }
    return false;
  }, []);

  // Memoize the returned object so callers can list it in their
  // useEffect/useCallback deps without churning.
  return useMemo(
    () => ({ markPushed, isPushed, consumePushed }),
    [markPushed, isPushed, consumePushed],
  );
}
