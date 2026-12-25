import { apiFetch } from "@/api/client";

import type { TabularOntologyMapping } from "./api";

/** Pause or resume a mapping's automatic re-runs; a manual run still works. */
export function setTabularMappingAutomaticRefreshPaused(
  mappingId: string,
  paused: boolean,
) {
  return apiFetch<TabularOntologyMapping>(
    `/ontology/tabular/mappings/${encodeURIComponent(mappingId)}/${paused ? "pause" : "resume"}`,
    { method: "POST" },
  );
}

export function isAutomaticRefreshPaused(mapping: TabularOntologyMapping) {
  return Boolean(mapping.automatic_refresh_paused_at);
}
