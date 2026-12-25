import { createContext, useContext, useCallback, useEffect, useRef } from "react";
export const NodeCardIntentContext = createContext<(id: string | null, entityType?: string) => void>(() => {});
export const useNodeCardIntent = () => useContext(NodeCardIntentContext);

/** Defer GPU picking until the pointer rests; do not read GPU pixels on every move. */
export function useNodeCardHover() {
  const intent = useNodeCardIntent();
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), [intent]);
  return useCallback((pick: (() => string | null) | null) => {
    clearTimeout(timer.current);
    if (pick) timer.current = setTimeout(() => intent(pick()), 75);
    else intent(null);
  }, [intent]);
}
