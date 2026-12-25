import { useCallback, useRef, useState } from "react";

import type { SpatialEntityPlacement } from "./spatialPlacements";

type DraftMap = Map<string, SpatialEntityPlacement>;
interface DraftHistory { scope: string; past: DraftMap[]; present: DraftMap; future: DraftMap[] }

function copy(value: DraftMap): DraftMap {
  return new Map(value);
}

export function useSpatialDraftHistory(scope: string) {
  const [history, setHistory] = useState<DraftHistory>({
    scope, past: [], present: new Map(), future: [],
  });
  const transactionStart = useRef<DraftMap | null>(null);
  const current = history.scope === scope
    ? history : { scope, past: [], present: new Map(), future: [] };

  const begin = useCallback(() => {
    transactionStart.current = copy(current.present);
  }, [current.present]);
  const update = useCallback((entityId: string, placement: SpatialEntityPlacement) => {
    setHistory((current) => {
      const active = current.scope === scope
        ? current : { scope, past: [], present: new Map(), future: [] };
      const present = copy(active.present);
      present.set(entityId, placement);
      return { ...active, present };
    });
  }, [scope]);
  const commit = useCallback(() => {
    const start = transactionStart.current;
    transactionStart.current = null;
    if (!start) return;
    setHistory((current) => ({
      scope,
      past: [...(current.scope === scope ? current.past : []), start].slice(-100),
      present: current.scope === scope ? current.present : new Map(),
      future: [],
    }));
  }, [scope]);
  const undo = useCallback(() => setHistory((current) => {
    if (current.scope !== scope) return { scope, past: [], present: new Map(), future: [] };
    const previous = current.past.at(-1);
    if (!previous) return current;
    return {
      scope,
      past: current.past.slice(0, -1),
      present: copy(previous),
      future: [copy(current.present), ...current.future].slice(0, 100),
    };
  }), [scope]);
  const redo = useCallback(() => setHistory((current) => {
    if (current.scope !== scope) return { scope, past: [], present: new Map(), future: [] };
    const next = current.future[0];
    if (!next) return current;
    return {
      scope,
      past: [...current.past, copy(current.present)].slice(-100),
      present: copy(next),
      future: current.future.slice(1),
    };
  }), [scope]);
  const discard = useCallback(() => {
    transactionStart.current = null;
    setHistory({ scope, past: [], present: new Map(), future: [] });
  }, [scope]);

  return {
    drafts: current.present,
    begin,
    update,
    commit,
    undo,
    redo,
    discard,
    canUndo: current.past.length > 0,
    canRedo: current.future.length > 0,
    dirty: current.present.size > 0,
  };
}
