import { useCallback, useEffect, useRef, useState } from "react";


export interface PolledFetchState<T> {
  data: T | null;
  error: string | null;
  reload: () => void;
}

/** Run `fetcher` for `key` (null skips) and again `pollMs` after each answer, so a
 *  live view stays current. A slow answer is never overlapped by the next read, a
 *  hidden tab is not polled, and a failed re-read keeps the last good data. */
export function usePolledFetch<T>(
  key: string | null,
  fetcher: (signal: AbortSignal) => Promise<T>,
  pollMs: number | null,
): PolledFetchState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  useEffect(() => {
    setData(null);
    setError(null);
  }, [key]);
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    let timer: number | null = null;
    const schedule = () => {
      if (pollMs && !controller.signal.aborted) {
        timer = window.setTimeout(tick, pollMs);
      }
    };
    const tick = () => {
      if (document.hidden) {
        schedule();
        return;
      }
      fetcherRef
        .current(controller.signal)
        .then((next) => {
          if (controller.signal.aborted) return;
          setData(next);
          setError(null);
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          setError(err instanceof Error ? err.message : String(err));
        })
        .finally(schedule);
    };
    tick();
    return () => {
      controller.abort();
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [key, pollMs, version]);
  const reload = useCallback(() => setVersion((value) => value + 1), []);
  return { data, error, reload };
}
