import { useCallback, useMemo } from "react";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { accessRequest } from "./api";

const NONE: ReadonlySet<string> = new Set();
/** The most ids one question asks about, as the server allows. */
const MAX_IDS = 200;

/**
 * Which of these items are hidden until someone confirms a sheet change.
 *
 * A held item reads as "not found" everywhere, so a page asks this to say why
 * instead. Only people who may see access settings are told; for everyone
 * else the set stays empty and the page keeps its usual wording.
 */
export function useHeldItems(
  projectId: string | null,
  kind: string,
  ids: readonly string[],
): ReadonlySet<string> {
  const { can } = useAdminCan();
  const wanted = useMemo(
    () => [...new Set(ids)].sort().slice(0, MAX_IDS),
    [ids],
  );
  const key =
    projectId && wanted.length > 0 && can("access.rules.read")
      ? `${projectId}:${kind}:${wanted.join(",")}`
      : null;
  const fetchHeld = useCallback(
    () =>
      accessRequest<{ held: string[] }>(
        { projectId: projectId as string, tenantId: null },
        `/held-items?kind=${encodeURIComponent(kind)}&${wanted
          .map((id) => `ids=${encodeURIComponent(id)}`)
          .join("&")}`,
      ),
    [projectId, kind, wanted],
  );
  const { data } = usePolledFetch(key, fetchHeld, null);
  return useMemo(() => (data ? new Set(data.held) : NONE), [data]);
}
