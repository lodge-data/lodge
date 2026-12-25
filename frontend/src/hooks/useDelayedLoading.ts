import { useEffect, useRef, useState } from "react";

export function useDelayedLoading(isLoading: boolean, delayMs = 200): boolean {
  const [show, setShow] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }

    if (isLoading) {
      timerRef.current = setTimeout(() => setShow(true), delayMs);
    } else {
      // Each load waits out the delay again. Without this the first slow load
      // spends the delay for every later one, which is the whole point of it.
      setShow(false);
    }

    return () => {
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [isLoading, delayMs]);

  return isLoading && show;
}
