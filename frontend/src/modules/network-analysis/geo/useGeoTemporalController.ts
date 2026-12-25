import { useCallback, useEffect, useRef, useState } from "react";

import {
  advanceGeoTemporalSelection,
  createDefaultGeoTemporalSelection,
  GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS,
  rateForWindow,
  geoTemporalAtEnd,
  parseGeoTemporalSelection,
  selectionForCustomWindow,
  selectionForRecentWindow,
  isDefaultShapedSelection,
  serialiseGeoTemporalSelection,
  selectionContainingPlayhead,
  withGeoTemporalPlayhead,
  type GeoTemporalRate,
  type GeoTemporalSelection,
} from "./geoTemporal";
import type { GeoActionSimulation } from "./geoActionSimulation";

export interface WorldTimeSimulation {
  startEpochSeconds: number;
  endEpochSeconds: number;
}

export interface WorldTimeControllerState<
  TSimulation extends WorldTimeSimulation = WorldTimeSimulation,
> {
  selection: GeoTemporalSelection;
  playing: boolean;
  live: boolean;
  bufferedLiveUpdates: number;
  liveRevision: number;
  simulation: TSimulation | null;
  getPersistedSelection: () => Record<string, number>;
  setPlayhead: (epochSeconds: number) => void;
  setRate: (rate: GeoTemporalRate) => void;
  setCustomWindow: (
    startEpochSeconds: number,
    endEpochSeconds: number,
  ) => boolean;
  selectRecentWindow: (durationSeconds: number) => void;
  resetWindow: () => void;
  advanceLiveWindow: (epochSeconds?: number) => void;
  goLive: () => void;
  enterSimulation: (simulation: TSimulation) => void;
  exitSimulation: () => void;
  acceptLiveUpdate: (epochSeconds?: number) => boolean;
  restart: () => void;
  togglePlayback: () => void;
  restore: (value: unknown) => boolean;
}

export type GeoTemporalControllerState =
  WorldTimeControllerState<GeoActionSimulation>;

export function useWorldTimeController<
  TSimulation extends WorldTimeSimulation = WorldTimeSimulation,
>(initialValue?: unknown): WorldTimeControllerState<TSimulation> {
  // A saved clock that nobody shaped is a saved default, not a choice: it
  // opens at NOW, not at the instant the workspace happened to be saved.
  const [selection, setSelection] = useState<GeoTemporalSelection>(() => {
    const persisted = parseGeoTemporalSelection(initialValue);
    return persisted !== null && !isDefaultShapedSelection(persisted)
      ? persisted
      : createDefaultGeoTemporalSelection();
  });
  const selectionRef = useRef(selection);
  // Automatic live observations move the visible window, but they are not a
  // workspace edit. Keeping the last operator-authored selection separate
  // prevents the persistence poll from PATCHing the workspace on every ping.
  const persistedSelectionRef = useRef(selection);
  const [playing, setPlaying] = useState(false);
  const [live, setLive] = useState(() => {
    // Same predicate as clock ownership below: a persisted default-shaped
    // selection is a saved default, and an untouched clock follows live.
    const persisted = parseGeoTemporalSelection(initialValue);
    return persisted === null || isDefaultShapedSelection(persisted);
  });
  const [bufferedLiveUpdates, setBufferedLiveUpdates] = useState(0);
  const [liveRevision, setLiveRevision] = useState(0);
  const [simulation, setSimulation] = useState<TSimulation | null>(null);
  // True once an operator gesture or a shaped restore owns the clock. A
  // persisted selection that is still default-shaped is not a choice:
  // persistence saves the clock whether or not anyone touched it.
  const clockOwnedRef = useRef(
    (() => {
      const persisted = parseGeoTemporalSelection(initialValue);
      return persisted !== null && !isDefaultShapedSelection(persisted);
    })(),
  );
  const beforeSimulationRef = useRef<{
    selection: GeoTemporalSelection;
    live: boolean;
  } | null>(null);
  // The window ``goLive`` narrowed away from, written there and nowhere
  // else. Following live needs a sensor-width window, but the operator did
  // not choose that width: a map of sixteen years of location history left
  // showing last month after one visit to live has lost its data. Every exit
  // from live goes through ``exitLive``; an exit that picks its own window
  // discards the memory, any other exit puts the window back.
  const beforeLiveRef = useRef<GeoTemporalSelection | null>(null);

  const commit = useCallback((next: GeoTemporalSelection, persist = true) => {
    selectionRef.current = next;
    if (persist) persistedSelectionRef.current = next;
    setSelection(next);
  }, []);

  const exitLive = useCallback(
    (restoreWindow: boolean) => {
      setLive(false);
      const before = beforeLiveRef.current;
      beforeLiveRef.current = null;
      // Restored, not authored, so not persisted as an edit.
      if (restoreWindow && before) commit(before, false);
    },
    [commit],
  );

  useEffect(() => {
    if (!playing || typeof requestAnimationFrame !== "function") return;
    let frame = 0;
    let lastAdvancedAt: number | null = null;
    let pendingElapsedMs = 0;
    const tick = (now: number) => {
      if (lastAdvancedAt === null) lastAdvancedAt = now;
      pendingElapsedMs += now - lastAdvancedAt;
      lastAdvancedAt = now;
      // The map owns a frame-rate visual clock. React state is the semantic
      // replay clock used by inspectors, alerts, persistence, and the slider;
      // updating that whole workbench at 60 Hz drops frames without adding
      // information. Five updates per second keeps those surfaces responsive
      // while the map interpolates independently on every display frame.
      if (pendingElapsedMs < 200) {
        frame = requestAnimationFrame(tick);
        return;
      }
      const next = advanceGeoTemporalSelection(
        selectionRef.current,
        pendingElapsedMs / 1_000,
      );
      pendingElapsedMs = 0;
      commit(next);
      if (geoTemporalAtEnd(next)) {
        setPlaying(false);
        return;
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [commit, playing]);

  const setPlayhead = useCallback(
    (epochSeconds: number) => {
      clockOwnedRef.current = true;
      setPlaying(false);
      exitLive(true);
      commit(selectionContainingPlayhead(selectionRef.current, epochSeconds));
    },
    [commit, exitLive],
  );

  const setRate = useCallback(
    (rate: GeoTemporalRate) => {
      clockOwnedRef.current = true;
      commit({ ...selectionRef.current, rate });
    },
    [commit],
  );

  const setCustomWindow = useCallback(
    (startEpochSeconds: number, endEpochSeconds: number) => {
      const next = selectionForCustomWindow(startEpochSeconds, endEpochSeconds);
      if (!next) return false;
      clockOwnedRef.current = true;
      setPlaying(false);
      exitLive(false);
      commit(next);
      return true;
    },
    [commit, exitLive],
  );

  const selectRecentWindow = useCallback(
    (durationSeconds: number) => {
      const next = selectionForRecentWindow(
        selectionRef.current,
        durationSeconds,
      );
      if (!next) return;
      clockOwnedRef.current = true;
      setPlaying(false);
      exitLive(false);
      commit(next);
    },
    [commit, exitLive],
  );

  const restart = useCallback(() => {
    setPlaying(false);
    exitLive(true);
    commit(
      withGeoTemporalPlayhead(
        selectionRef.current,
        selectionRef.current.startEpochSeconds,
      ),
    );
  }, [commit, exitLive]);

  const resetWindow = useCallback(() => {
    clockOwnedRef.current = true;
    setPlaying(false);
    setLive(true);
    beforeLiveRef.current = null;
    commit(createDefaultGeoTemporalSelection());
  }, [commit]);

  const advanceLiveWindow = useCallback(
    (epochSeconds = Math.floor(Date.now() / 1_000)) => {
      const current = selectionRef.current;
      const endEpochSeconds = Math.max(
        current.endEpochSeconds,
        Math.round(epochSeconds),
      );
      const duration = current.endEpochSeconds - current.startEpochSeconds;
      setPlaying(false);
      setLive(true);
      setBufferedLiveUpdates(0);
      commit(
        {
          ...current,
          startEpochSeconds: endEpochSeconds - duration,
          endEpochSeconds,
          playheadEpochSeconds: endEpochSeconds,
        },
        false,
      );
    },
    [commit],
  );

  const goLive = useCallback(() => {
    setSimulation(null);
    beforeSimulationRef.current = null;
    setBufferedLiveUpdates(0);
    setLiveRevision((current) => current + 1);
    // Live-following is sensor semantics: every ping refetches the window's
    // sidecars. An operator-authored window wider than a year must not become
    // a years-wide live query on every ping, so going live from one narrows
    // to the sensor default; a window already at sensor scale keeps its width.
    const width =
      selectionRef.current.endEpochSeconds -
      selectionRef.current.startEpochSeconds;
    if (width > 366 * 86_400) {
      const now = Math.floor(Date.now() / 1_000);
      beforeLiveRef.current = selectionRef.current;
      commit(
        {
          ...selectionRef.current,
          startEpochSeconds: now - GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS,
          endEpochSeconds: now,
          playheadEpochSeconds: now,
          rate: rateForWindow(GEO_TEMPORAL_DEFAULT_WINDOW_SECONDS),
        },
        false,
      );
    }
    advanceLiveWindow(Math.floor(Date.now() / 1_000));
  }, [advanceLiveWindow, commit]);

  const enterSimulation = useCallback(
    (nextSimulation: TSimulation) => {
      if (!simulation) {
        beforeSimulationRef.current = {
          selection: selectionRef.current,
          live,
        };
      }
      setPlaying(false);
      setLive(false);
      setSimulation(nextSimulation);
      commit(
        {
          startEpochSeconds: nextSimulation.startEpochSeconds,
          endEpochSeconds: nextSimulation.endEpochSeconds,
          playheadEpochSeconds: nextSimulation.startEpochSeconds,
          rate: rateForWindow(
            nextSimulation.endEpochSeconds - nextSimulation.startEpochSeconds,
          ),
        },
        false,
      );
    },
    [commit, live, simulation],
  );

  const exitSimulation = useCallback(() => {
    const previous = beforeSimulationRef.current;
    setPlaying(false);
    setSimulation(null);
    beforeSimulationRef.current = null;
    if (!previous) {
      setLive(true);
      commit(createDefaultGeoTemporalSelection(), false);
      return;
    }
    setLive(previous.live);
    commit(previous.selection, false);
  }, [commit]);

  const acceptLiveUpdate = useCallback(
    (epochSeconds = Math.floor(Date.now() / 1_000)) => {
      if (!live) {
        setBufferedLiveUpdates((current) => current + 1);
        return false;
      }
      setLiveRevision((current) => current + 1);
      advanceLiveWindow(epochSeconds);
      return true;
    },
    [advanceLiveWindow, live],
  );

  const togglePlayback = useCallback(() => {
    exitLive(true);
    if (geoTemporalAtEnd(selectionRef.current)) {
      commit(
        withGeoTemporalPlayhead(
          selectionRef.current,
          selectionRef.current.startEpochSeconds,
        ),
      );
    }
    setPlaying((current) => !current);
  }, [commit, exitLive]);

  const restore = useCallback(
    (value: unknown) => {
      const next = parseGeoTemporalSelection(value);
      if (!next) return false;
      // A restored default is a saved default, not a decision -- see the
      // ref's comment. It never overwrites a clock someone shaped, and on an
      // unshaped clock it means "now", not the instant it was saved at.
      if (isDefaultShapedSelection(next)) {
        persistedSelectionRef.current = next;
        if (!clockOwnedRef.current) commit(createDefaultGeoTemporalSelection(), false);
        return true;
      }
      clockOwnedRef.current = true;
      setPlaying(false);
      exitLive(false);
      persistedSelectionRef.current = next;
      commit(next);
      return true;
    },
    [commit, exitLive],
  );

  const getPersistedSelection = useCallback(
    () => serialiseGeoTemporalSelection(persistedSelectionRef.current),
    [],
  );

  return {
    selection,
    playing,
    live,
    bufferedLiveUpdates,
    liveRevision,
    simulation,
    getPersistedSelection,
    setPlayhead,
    setRate,
    setCustomWindow,
    selectRecentWindow,
    resetWindow,
    advanceLiveWindow,
    goLive,
    enterSimulation,
    exitSimulation,
    acceptLiveUpdate,
    restart,
    togglePlayback,
    restore,
  };
}

/** Geographic adapter kept as a compatibility boundary for map call sites. */
export function useGeoTemporalController(
  initialValue?: unknown,
): GeoTemporalControllerState {
  return useWorldTimeController<GeoActionSimulation>(initialValue);
}
