import { useEffect, useRef } from "react";
import { apiFetch, ApiRequestError } from "@/api/client";
import { parseConnectionRequirement } from "@/modules/admin/connectors/contextualConnection";
import { useContextualConnection } from "@/modules/admin/connectors/useContextualConnection";
import type { OperationRunSummary } from "./api";

export function useOperationConnectionRepair(run: OperationRunSummary) {
  const connection = useContextualConnection(run.project_id);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), [run.id]);
  const repair = async (error: unknown) => {
    if (!(error instanceof ApiRequestError) || error.status !== 409)
      return false;
    const detail = error.rawDetail as {
      code?: string;
      connection?: unknown;
    } | null;
    if (detail?.code !== "connection_required") return false;
    const requirement = parseConnectionRequirement(detail.connection);
    if (!requirement) return false;
    const controller = new AbortController();
    active.current = controller;
    try {
      const id = await connection.prompt(requirement, controller.signal);
      if (!id || controller.signal.aborted) return false;
      await apiFetch(
        `/ontology/operation-runs/${run.id}/connection?project_id=${encodeURIComponent(run.project_id)}`,
        {
          method: "PATCH",
          signal: controller.signal,
          body: JSON.stringify({ connector_id: id }),
        },
      );
      return true;
    } finally {
      if (active.current === controller) active.current = null;
    }
  };
  return { repair, dialog: connection.dialog };
}
