import { useEffect, useState } from "react";

import { useLatest } from "@/hooks/useLatest";
import { boxOf, sameBox, type Box } from "./tourGeometry";
import type { TourStep } from "./tourSteps";

/** How often the target is looked up and re-measured. Layout moves under the
 * tour (panes resize, pages load), so the spotlight follows by polling. */
const POLL_MS = 150;
const WAIT_MS = 8000;
const OPTIONAL_WAIT_MS = 2500;
const APP_WAIT_MS = 300;

export type TargetState = "waiting" | "found" | "missing";

/** Finds the step's target, clicking its `via` nav item first when it is not
 * on screen, and keeps its box current while the step is shown. */
export function useTourTarget(
  step: TourStep,
  /** Opens the app the tour is about. */
  openApp?: () => void,
): {
  box: Box | null;
  state: TargetState;
} {
  // Going somewhere gives it a new identity, which must not look again.
  const open = useLatest(openApp);
  const [box, setBox] = useState<Box | null>(null);
  const [state, setState] = useState<TargetState>("waiting");

  useEffect(() => {
    const selector = step.target;
    setBox(null);
    if (step.reopensApp) open.current?.();
    if (!selector) {
      setState("found");
      return;
    }
    setState("waiting");
    const started = Date.now();
    let found = false;
    let opened = false;
    let clicked = false;
    const look = () => {
      const next = boxOf(document.querySelector(selector));
      if (next) {
        found = true;
        if (step.opens && !clicked) {
          clicked = true;
          document.querySelector<HTMLElement>(selector)?.click();
        }
        setState("found");
        setBox((previous) => (sameBox(previous, next) ? previous : next));
        return;
      }
      // Seen once, then gone: the person navigated. Keep the card, drop the hole.
      setBox(null);
      if (found) return;
      // On a phone, going to the app closes the chat: open it after that.
      const settled = !step.reopensApp || Date.now() - started > APP_WAIT_MS;
      if (step.via && !opened && settled) {
        opened = true;
        document.querySelector<HTMLElement>(step.via)?.click();
      }
      // The tour's first page is still loading the app when it starts.
      if (step.app && !opened && Date.now() - started > APP_WAIT_MS) {
        opened = true;
        open.current?.();
      }
      const limit = step.optional && !step.app ? OPTIONAL_WAIT_MS : WAIT_MS;
      if (Date.now() - started > limit) {
        setState("missing");
        window.clearInterval(timer);
      }
    };
    const timer = window.setInterval(look, POLL_MS);
    look();
    return () => window.clearInterval(timer);
  }, [open, step]);

  return { box, state };
}
