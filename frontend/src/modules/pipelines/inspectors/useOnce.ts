import { usePolledFetch } from "@/hooks/usePolledFetch";

/** Load once per key (null loads nothing); `loading` until an answer or an error arrives. */
export function useOnce<T>(key: string | null, load: () => Promise<T>) {
  const { data, error } = usePolledFetch(key, load, null);
  return {
    data,
    loading: key !== null && data === null && error === null,
    failed: error !== null,
  };
}
