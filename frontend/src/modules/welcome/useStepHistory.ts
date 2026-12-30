import { useCallback, useEffect, useEffectEvent, useRef } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import type { WelcomeStep } from "./model";

interface StepState {
  step?: WelcomeStep;
}

/**
 * Gives each step its own entry in the browser's history, so the browser's
 * Back button goes to the step before instead of leaving the page. Returns
 * how to record a step the person moved to.
 */
export function useStepHistory(
  step: WelcomeStep,
  onReturn: (step: WelcomeStep) => void,
) {
  const location = useLocation();
  const navigate = useNavigate();
  const { key, pathname } = location;
  const state = useRef(location.state as object | null);
  const current = useRef(step);
  const seen = useRef<string | null>(null);

  const record = useCallback(
    (next: WelcomeStep, replace = false) => {
      if (current.current === next) return;
      current.current = next;
      navigate(pathname, { replace, state: { ...state.current, step: next } });
    },
    [navigate, pathname],
  );

  const arrived = useEffectEvent(() => {
    const entry = (location.state as StepState | null)?.step;
    const first = seen.current === null;
    seen.current = key;
    // The saved progress decides where a visit starts, not an old entry.
    if (first) {
      if (entry !== current.current)
        navigate(pathname, {
          replace: true,
          state: { ...state.current, step: current.current },
        });
      return;
    }
    if (!entry || entry === current.current) return;
    current.current = entry;
    onReturn(entry);
  });
  useEffect(() => arrived(), [key]);

  return record;
}
