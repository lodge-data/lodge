import { useCallback, useEffect, useRef, useState } from "react";

import type { EntityDetail } from "../entity-types";
import {
  isSupersededRead,
  readEntityDetailStaged,
  settledDetail,
} from "../entityDetailReads";
import { defineSourceText } from "@/lib/i18n";


export function useSpatialEntitySelection(projectId: string) {
  const [entity, setEntity] = useState<EntityDetail | null>(null);
  const [selectedEntityId, setSelectedEntityId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestRef = useRef<AbortController | null>(null);

  const clear = useCallback(() => {
    requestRef.current?.abort();
    requestRef.current = null;
    setEntity(null);
    setSelectedEntityId(null);
    setLoading(false);
    setError(null);
  }, []);

  const select = useCallback(
    (entityId: string | null) => {
      if (!entityId || !projectId) {
        clear();
        return;
      }
      requestRef.current?.abort();
      const controller = new AbortController();
      requestRef.current = controller;
      setSelectedEntityId(entityId);
      setLoading(true);
      setError(null);
      let shown: EntityDetail | null = null;
      void readEntityDetailStaged({
        entityId,
        projectId,
        includeMetrics: true,
        signal: controller.signal,
        onSummary: (summary) => {
          shown = { ...summary, detail_status: "summary" };
          setEntity(shown);
          setLoading(false);
        },
      })
        .then((detail) => {
          if (!controller.signal.aborted) setEntity(settledDetail(detail));
        })
        .catch((cause) => {
          if (controller.signal.aborted) return;
          // Keep what is shown. A superseded read is not a failure.
          setEntity(shown ? settledDetail(shown) : null);
          if (isSupersededRead(cause)) return;
          setError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Could not load object details"),
          );
        })
        .finally(() => {
          if (requestRef.current === controller) {
            requestRef.current = null;
            setLoading(false);
          }
        });
    },
    [clear, projectId],
  );

  useEffect(() => clear, [clear]);
  return { entity, selectedEntityId, loading, error, select, clear };
}
