import { useEffect, useMemo, useState } from "react";

import { listMembers, type ProjectMember } from "@/modules/members/api";

interface LoadedMembers {
  projectId: string;
  members: ProjectMember[];
}

/**
 * Resolves asset owner ids to the person's name.
 *
 * Asset payloads carry `owner_id` only, so every owner surface -- the filter,
 * the group-by-owner headers -- used to print a sliced uuid. Project
 * membership is the name source, and one read covers every owner on the page.
 *
 * A failed read is not surfaced: owner names are an enrichment and callers
 * already fall back to the id, so a members request that 403s on a project the
 * viewer can see but not administer must not break the asset list.
 */
export function useProjectOwnerNames(
  projectId: string | null,
): (ownerId: string) => string | null {
  const [loaded, setLoaded] = useState<LoadedMembers | null>(null);

  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    listMembers(projectId)
      .then((result) => {
        if (!cancelled) setLoaded({ projectId, members: result.members });
      })
      .catch(() => {
        // Names stay unresolved; callers fall back to the id.
      });
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  const byId = useMemo(() => {
    const map = new Map<string, string>();
    // Ignore members still held from a previously viewed project rather than
    // labelling this project's assets with the wrong people.
    if (!projectId || loaded?.projectId !== projectId) return map;
    for (const member of loaded.members) {
      // Prefer the name they chose; an email still identifies a person, which
      // a uuid does not.
      const name = member.display_name?.trim() || member.email?.trim();
      if (name) map.set(member.user_id, name);
    }
    return map;
  }, [projectId, loaded]);

  return useMemo(() => (ownerId: string) => byId.get(ownerId) ?? null, [byId]);
}
