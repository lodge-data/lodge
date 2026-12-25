import { useEffect, useRef, useState } from "react";
import type { GraphMeta } from "@/modules/network-analysis/types";
import { readPublicGraphPath } from "./publicGraphRead";

type Page = NonNullable<GraphMeta["type_counts_page"]>;
export function usePublicGraphTypePages(token: string, meta: GraphMeta, kind: "entity" | "relationship") {
  const base = kind === "entity" ? meta.type_counts : meta.relationship_type_counts;
  const firstPage = kind === "entity" ? meta.type_counts_page : meta.relationship_type_counts_page;
  const [loaded, setLoaded] = useState<{ base: typeof base; items: typeof base; page: Page } | null>(null);
  const [pending, setPending] = useState<typeof base | null>(null);
  const [errorBase, setErrorBase] = useState<typeof base | null>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), [base, token]);
  const loading = pending === base;
  const error = errorBase === base;
  const current = loaded?.base === base ? loaded : null;
  const items = current?.items ?? base;
  const page = current?.page ?? firstPage;
  const more = page?.has_more && page.next_offset !== null;
  const loadMore = async () => {
    if (!more || loading) return;
    controller.current?.abort();
    const request = new AbortController();
    controller.current = request;
    setPending(base);
    setErrorBase(null);
    try {
      const params = new URLSearchParams({ kind, offset: String(page.next_offset), limit: "100" });
      const result = await readPublicGraphPath<{ items: typeof base; page: Page }>(
        `/embeds/${encodeURIComponent(token)}/graph/type-counts?${params}`, { signal: request.signal },
      );
      if (request.signal.aborted) return;
      setLoaded({ base, items: { ...items, ...result.items }, page: result.page });
    } catch {
      if (!request.signal.aborted) setErrorBase(base);
    } finally {
      if (!request.signal.aborted) setPending(null);
    }
  };
  return { items, total: page?.total ?? Object.keys(items).length, loadMore: more ? loadMore : undefined, loading, error };
}
