import { defineText, type LocalizedText } from "@/lib/i18n";
import { hasNarrowingFilters } from "./networkGraphParams";
import type { GraphMeta, NetworkFilters } from "./types";
import { DEFAULT_FILTERS } from "./useNetworkData";

export type RelationalEmptyCause =
  "error" | "focus_excluded" | "filtered" | "no_data";

/**
 * Why a settled relational pane drew nothing.
 *
 * Every zero-node answer used to read "No ontology data in this project yet",
 * including a focus whose center the pane's own type filter excluded: an app
 * whose map layers were hazards focused a country, the server said
 * ``center_missing``, and a 60k-entity project claimed to be empty. Each
 * cause has its own way out, so each gets its own copy.
 */
export function relationalEmptyCause(
  meta: GraphMeta | null,
  filters: NetworkFilters,
  error: string | null,
): RelationalEmptyCause {
  if (error) return "error";
  if (meta?.graph_window?.center_missing) return "focus_excluded";
  if (hasNarrowingFilters(filters)) return "filtered";
  return "no_data";
}

export interface RelationalEmptyAction {
  label: LocalizedText;
  overrides: Partial<NetworkFilters>;
}

/** The reloads that get a pane out of ``cause``. */
export function relationalEmptyActions(
  cause: RelationalEmptyCause,
  filters: NetworkFilters,
): RelationalEmptyAction[] {
  if (cause === "focus_excluded") {
    // The center is usually excluded by type: an app's map layers become the
    // pane's type filter, and a focused country is not a hazard.
    return [
      ...(filters.entity_types.length > 0
        ? [
            {
              label: defineText("Show all types"),
              overrides: { entity_types: [] },
            },
          ]
        : []),
      {
        label: defineText("Clear focus"),
        overrides: { center_entity_ids: [] },
      },
    ];
  }
  if (cause === "filtered") {
    // Every narrowing filter back to its default; the node budget and hop
    // count are the operator's view settings, not filters, so they stay.
    const {
      entity_types,
      relationship_types,
      min_mention_count,
      center_entity_ids,
      property_filters,
    } = DEFAULT_FILTERS;
    return [
      {
        label: defineText("Clear filters"),
        overrides: {
          entity_types,
          relationship_types,
          min_mention_count,
          center_entity_ids,
          property_filters,
        },
      },
    ];
  }
  return [];
}

export const RELATIONAL_EMPTY_MESSAGES: Record<
  RelationalEmptyCause,
  LocalizedText
> = {
  error: defineText("The graph could not be loaded."),
  focus_excluded: defineText(
    "The focused entity is not in the graph under the current filters.",
  ),
  filtered: defineText("Nothing matches the current filters."),
  no_data: defineText("No ontology data in this project yet."),
};
