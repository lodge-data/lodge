import { useCallback } from "react";
import { apiFetch } from "@/api/client";
import { usePolledFetch, type PolledFetchState } from "./usePolledFetch";
export type { PolledFetchState } from "./usePolledFetch";

/** `usePolledFetch` for a plain GET of `path`. */
export function usePolledGet<T>(
  path: string | null,
  pollMs: number | null,
): PolledFetchState<T> {
  const fetcher = useCallback(
    (signal: AbortSignal) => apiFetch<T>(path ?? "", { signal }),
    [path],
  );
  return usePolledFetch(path, fetcher, pollMs);
}
