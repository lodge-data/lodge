import { useEffect, useState } from "react";

import { boxOf, sameBox, type Box } from "./tourGeometry";
import type { TourStep } from "./tourSteps";

/** How often the target is looked up and re-measured. Layout moves under the
 * tour (panes resize, pages load), so the spotlight follows by polling. */
const POLL_MS = 150;
const WAIT_MS = 8000;
const OPTIONAL_WAIT_MS = 2500;

export type TargetState = "waiting" | "found" | "missing";

/** Finds the step's target, clicking its `via` nav item first when it is not
 * on screen, and keeps its box current while the step is shown. */
export function useTourTarget(step: TourStep): {
  box: Box | null;
  state: TargetState;
} {
  const [box, setBox] = useState<Box | null>(null);
  const [state, setState] = useState<TargetState>("waiting");

  useEffect(() => {
    const selector = step.target;
    setBox(null);
    if (!selector) {
      setState("found");
      return;
    }
    setState("waiting");
    const started = Date.now();
    let found = false;
    let opened = false;
    const look = () => {
      const next = boxOf(document.querySelector(selector));
      if (next) {
        found = true;
        setState("found");
        setBox((previous) => (sameBox(previous, next) ? previous : next));
        return;
      }
      // Seen once, then gone: the person navigated. Keep the card, drop the hole.
      setBox(null);
      if (found) return;
      if (step.via && !opened) {
        opened = true;
        document.querySelector<HTMLElement>(step.via)?.click();
      }
      const limit = step.optional ? OPTIONAL_WAIT_MS : WAIT_MS;
      if (Date.now() - started > limit) {
        setState("missing");
        window.clearInterval(timer);
      }
    };
    const timer = window.setInterval(look, POLL_MS);
    look();
    return () => window.clearInterval(timer);
  }, [step]);

  return { box, state };
}
