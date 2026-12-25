import { useEffect, useState } from "react";
import { apiReadScope } from "@/api/readScope";
import { EntityDetailPanel } from "@/modules/network-analysis/EntityDetailPanel";
import {
  isSupersededRead,
  readEntityDetailStaged,
  settledDetail,
} from "@/modules/network-analysis/entityDetailReads";
import type { EntityDetail } from "@/modules/network-analysis/types";
import { defineText, useI18n } from "@/lib/i18n";
import { Button } from "@/components/ui/button";

export function DataRecordInspector({
  projectId,
  id,
  onClose,
  onNavigate,
}: {
  projectId: string;
  id: string;
  onClose: () => void;
  onNavigate: (id: string) => void;
}) {
  const { t } = useI18n();
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{
    key: string;
    entity: EntityDetail | null;
    error: string;
  }>({ key: "", entity: null, error: "" });
  const key = `${apiReadScope()}:${projectId}:${id}`;
  const current = result.key === key ? result : null;
  useEffect(() => {
    const controller = new AbortController();
    setResult({ key, entity: null, error: "" });
    void readEntityDetailStaged({
      entityId: id,
      projectId,
      includeMetrics: false,
      signal: controller.signal,
      onSummary: (summary) => {
        if (!controller.signal.aborted) {
          setResult({ key, entity: summary, error: "" });
        }
      },
    })
      .then((entity) => {
        if (!controller.signal.aborted) {
          setResult({ key, entity: settledDetail(entity), error: "" });
        }
      })
      .catch((cause) => {
        if (!controller.signal.aborted && !isSupersededRead(cause))
          setResult({
            key,
            entity: null,
            error:
              cause instanceof Error
                ? cause.message
                : t(defineText("Could not load item")),
          });
      });
    return () => controller.abort();
  }, [id, projectId, key, revision, t]);
  return (
    <aside
      aria-label={t(defineText("Item details"))}
      className="absolute inset-y-0 right-0 z-20 w-full min-w-0 border-l bg-background @[760px]/data:relative @[760px]/data:w-[360px] @[760px]/data:shrink-0"
    >
      {current?.error ? (
        <div className="space-y-3 p-4">
          <p role="alert" className="text-sm text-destructive">
            {current.error}
          </p>
          <div className="flex gap-2">
            <Button size="sm" onClick={() => setRevision((value) => value + 1)}>
              {t("Retry")}
            </Button>
            <Button size="sm" variant="outline" onClick={onClose}>
              {t("Close")}
            </Button>
          </div>
        </div>
      ) : (
        <EntityDetailPanel
          entity={current?.entity ?? null}
          loading={!current?.entity}
          projectId={projectId}
          onClose={onClose}
          onNavigate={onNavigate}
        />
      )}
    </aside>
  );
}
