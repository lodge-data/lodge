import { useEffect, useRef, type MutableRefObject } from "react";

/**
 * Hold a mutable ref that always reads the latest value of a prop or
 * state variable, without re-running the consumer's own effects when
 * that value changes.
 *
 * Typical use: when a parent passes a callback that closes over fresh
 * state every render, but a child wants to call the "latest" callback
 * from inside a long-lived event listener (react-force-graph, D3,
 * DOM addEventListener) without tearing down and re-attaching the
 * listener on every render. Capture the callback in a ref via this
 * hook, then call `ref.current(...)` inside the stable handler.
 *
 * Example:
 *
 *     const onClickRef = useLatest(onClick);
 *     const stableHandler = useCallback((e) => onClickRef.current?.(e), []);
 *     // stableHandler has empty deps and survives parent re-renders.
 */
export function useLatest<T>(value: T): MutableRefObject<T> {
  const ref = useRef(value);
  useEffect(() => {
    ref.current = value;
  }, [value]);
  return ref;
}
