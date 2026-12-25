import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec } from "@/api/types";

/** Whether the project's organization can use this connector type, and if not,
 *  the plain reason to show before the user fills anything in. */
export function useConnectorEligibility(spec: ConnectorTypeSpec | null, projectId: string) {
  const [reason, setReason] = useState<string | null>(null);
  const connectorType = spec?.has_eligibility_check ? spec.connector_type : null;
  useEffect(() => {
    setReason(null);
    if (!connectorType || !projectId) return;
    const controller = new AbortController();
    apiFetch<{ eligible: boolean; reason: string | null }>(
      `/connectors/types/${encodeURIComponent(connectorType)}/eligibility?project_id=${encodeURIComponent(projectId)}`,
      { signal: controller.signal },
    )
      .then((result) => setReason(result.eligible ? null : result.reason))
      .catch(() => {
        // Creation re-checks eligibility and reports the same reason.
      });
    return () => controller.abort();
  }, [connectorType, projectId]);
  return reason;
}
