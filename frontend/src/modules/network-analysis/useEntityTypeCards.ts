/**
 * Per-entity-type summary-card templates, from the same entity-type listing
 * the map's icon hook reads (``apiFetch`` coalesces the two callers into one
 * request when both are in flight). The template is the third rung of the
 * card resolution ladder: embed/pane config wins over it, and it wins over
 * the built-in curated card.
 *
 * Also carries each type's id, because saving an edited card is a PATCH to
 * ``/admin/entity-types/{id}`` and the card editor only knows the type NAME.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import {
  parseNodeSummaryCardConfig,
  type NodeSummaryCardConfig,
} from "./nodeSummaryCard";

export interface EntityTypeCardEntry {
  typeId: string;
  card: NodeSummaryCardConfig | null;
}

interface EntityTypeCardRow {
  id?: unknown;
  name?: unknown;
  summary_card?: unknown;
}

const NO_CARDS: ReadonlyMap<string, EntityTypeCardEntry> = new Map();

export interface UseEntityTypeCardsResult {
  byType: ReadonlyMap<string, EntityTypeCardEntry>;
  refresh: () => void;
}

export function useEntityTypeCards(
  projectId: string | null,
): UseEntityTypeCardsResult {
  const [rows, setRows] = useState<{
    key: string;
    byType: ReadonlyMap<string, EntityTypeCardEntry>;
  } | null>(null);
  const [revision, setRevision] = useState(0);
  const key = `${projectId ?? ""}|${revision}`;

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ project_id: projectId });
    void apiFetch<EntityTypeCardRow[]>(`/admin/entity-types?${params}`, {
      signal: controller.signal,
    })
      .then((body) => {
        if (controller.signal.aborted) return;
        const byType = new Map<string, EntityTypeCardEntry>();
        for (const row of Array.isArray(body) ? body : []) {
          if (typeof row?.name !== "string" || !row.name) continue;
          if (typeof row?.id !== "string" || !row.id) continue;
          byType.set(row.name, {
            typeId: row.id,
            card: parseNodeSummaryCardConfig(row.summary_card),
          });
        }
        setRows({ key, byType });
      })
      // An embed's bridge refuses this path, and a viewer without the read
      // still gets the built-in card: absence of templates is a working
      // state, not an error to surface.
      .catch(() => {
        if (!controller.signal.aborted) setRows({ key, byType: NO_CARDS });
      });
    return () => controller.abort();
  }, [key, projectId]);

  const refresh = useCallback(() => setRevision((value) => value + 1), []);

  return useMemo(
    () => ({
      byType: rows?.key === key ? rows.byType : NO_CARDS,
      refresh,
    }),
    [key, refresh, rows],
  );
}
