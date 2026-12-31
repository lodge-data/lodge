import { useEffect, useSyncExternalStore } from "react";

import { claimMyTour } from "@/api/tour";

/** Set once the account has answered for this person in this browser. */
const CLAIMED_KEY_PREFIX = "lodge.tour.claimed.";
/** Where the browser recorded the tour before the account did. Someone who
 * finished it here must not have their first account claim start it again. */
const LEGACY_SEEN_KEY_PREFIX = "lodge.tour.v1.seen.";

/** The person's AI is building something: the tour shows where things are while
 * it works. Null for the full tour. */
export interface BuildingTour {
  aiName: string;
  aiLink: string | null;
  /** They work with Lodge's own chat, so the tour points at it. */
  chatHere: boolean;
}

let running = false;
let building: BuildingTour | null = null;
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

function run() {
  if (running) return;
  running = true;
  emit();
}

export function startTour() {
  if (!running) building = null;
  run();
}

/** Starts the short tour a person takes while their AI builds. */
export function startBuildingTour(tour: BuildingTour) {
  if (!running) building = tour;
  run();
}

export function currentBuildingTour(): BuildingTour | null {
  return building;
}

export function stopTour() {
  if (!running) return;
  running = false;
  emit();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useTourRunning(): boolean {
  return useSyncExternalStore(subscribe, () => running, () => false);
}

/** Surfaces on screen that already guide a new person, which the tour must
 * not cover. While one shows, the tour waits and starts once none does. */
let holds = 0;
let deferred = false;

/** Starts the tour now, or once no guiding surface is showing. */
export function requestTourStart() {
  if (holds > 0) {
    deferred = true;
    return;
  }
  startTour();
}

/** While ``held``, the tour waits: a start is deferred, and a tour already
 * running pauses and starts again from the beginning once released. */
export function useHoldTour(held: boolean) {
  useEffect(() => {
    if (!held) return;
    holds += 1;
    if (running) {
      deferred = true;
      stopTour();
    }
    return () => {
      holds -= 1;
      if (holds === 0 && deferred) {
        deferred = false;
        run();
      }
    };
  }, [held]);
}

/** The account records the automatic start, so it happens once per person,
 * not once per browser. Once the account has answered, this browser stops
 * asking; until then it asks at most once per page load. */
const claims = new Map<string, Promise<boolean>>();

export function shouldAutoStartTour(userId: string): Promise<boolean> {
  if (readMarker(CLAIMED_KEY_PREFIX + userId)) return Promise.resolve(false);
  let claim = claims.get(userId);
  if (!claim) {
    claim = claimMyTour().then(
      ({ claimed }) => {
        writeMarker(CLAIMED_KEY_PREFIX + userId);
        return claimed && !readMarker(LEGACY_SEEN_KEY_PREFIX + userId);
      },
      (error: unknown) => {
        // A failed claim never starts the tour, so it cannot loop; the next
        // page load asks again.
        claims.delete(userId);
        console.warn("Could not check whether the tour was seen", error);
        return false;
      },
    );
    claims.set(userId, claim);
  }
  return claim;
}

/** People who opened the welcome page on this page load. */
const welcomed = new Set<string>();

/** The welcome page is open, however they got there: it counts as the first
 * visit, so nothing later sends them back to it. */
export function claimWelcome(userId: string) {
  welcomed.add(userId);
  void shouldAutoStartTour(userId);
}

export function welcomeOpened(userId: string): boolean {
  return welcomed.has(userId);
}

/** Storage can throw in private windows; the account still decides. */
function readMarker(key: string): boolean {
  try {
    return window.localStorage.getItem(key) !== null;
  } catch {
    return false;
  }
}

function writeMarker(key: string) {
  try {
    window.localStorage.setItem(key, new Date().toISOString());
  } catch {
    // Without storage this browser simply asks the account again next load.
  }
}
