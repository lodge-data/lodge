import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { defineText, useI18n } from "@/lib/i18n";
import { useAuth } from "@/providers/AuthProvider";
import type { CompletenessAsset } from "@/modules/admin/ontologyCompleteness/types";
import {
  listTabularOntologyMappings,
  materializeTabularOntologyMapping,
  type TabularOntologyMapping,
  type TabularOntologyRun,
} from "@/modules/tabular-ontology/api";
import { TabularRunProgress } from "@/modules/tabular-ontology/TabularRunProgress";
import { RestoredMappingRun } from "@/modules/tabular-ontology/RestoredMappingRun";

/** Existing active mappings can run without opening the mapping editor. */
export function DataTableExtractionReview({
  projectId,
  table,
  onBack,
  onConfigure,
  onClose,
  onStartingChange,
}: {
  projectId: string;
  table: CompletenessAsset;
  onBack: () => void;
  onConfigure: () => void;
  onClose: () => void;
  onStartingChange?: (starting: boolean) => void;
}) {
  const { t } = useI18n();
  const canManage = useAuth().user?.is_admin === true;
  const [mappings, setMappings] = useState<TabularOntologyMapping[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [run, setRun] = useState<TabularOntologyRun | null>(null);
  const [starting, setStarting] = useState(false);
  const submitting = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void listTabularOntologyMappings(
      projectId,
      table.asset_id,
      false,
      controller.signal,
    )
      .then((rows) => {
        if (controller.signal.aborted) return;
        const active = rows.filter((mapping) => mapping.status === "active");
        setMappings(active);
        setSelectedId((current) =>
          active.some((mapping) => mapping.id === current)
            ? current
            : active.length === 1
              ? active[0].id
              : "",
        );
        setLoading(false);
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setError(
          cause instanceof Error ? cause.message : t("Failed to load mappings"),
        );
        setLoading(false);
      });
    return () => controller.abort();
  }, [projectId, table.asset_id, retry, t]);
  async function start() {
    if (
      submitting.current ||
      !canManage ||
      !mappings.some((mapping) => mapping.id === selectedId)
    )
      return;
    submitting.current = true;
    setStarting(true);
    onStartingChange?.(true);
    setError(null);
    try {
      setRun(await materializeTabularOntologyMapping(selectedId));
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : t(defineText("Failed to start pulling from files")),
      );
    } finally {
      submitting.current = false;
      setStarting(false);
      onStartingChange?.(false);
    }
  }
  return (
    <div className="space-y-4">
      <h3 className="text-base font-semibold">
        {t(defineText("Review the table extraction"))}
      </h3>
      <p className="break-words text-sm font-medium">{table.name}</p>
      {run ? (
        <>
          <RestoredMappingRun runId={run.id} initialRun={run} showCompleted>
            {(current, cancel, stopping) => (
              <TabularRunProgress
                run={current}
                onCancel={cancel}
                stopping={stopping}
              />
            )}
          </RestoredMappingRun>
          <Button variant="outline" onClick={onClose}>
            {t("Close")}
          </Button>
        </>
      ) : (
        <>
          {loading ? (
            <p role="status" className="text-sm text-muted-foreground">
              {t("Loading mappings…")}
            </p>
          ) : null}
          {error ? (
            <div role="alert" className="text-sm text-destructive">
              {error}
              <Button
                size="xs"
                variant="ghost"
                onClick={() => setRetry((value) => value + 1)}
              >
                {t("Reload mappings")}
              </Button>
            </div>
          ) : null}
          {!loading && !error && mappings.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {t(
                "This table needs an active mapping before extraction can start.",
              )}
            </p>
          ) : null}
          {!loading && mappings.length > 0 ? (
            <label className="grid gap-1.5 text-xs font-medium">
              {t("Mapping")}
              <select
                aria-label={t("Mapping")}
                className="h-9 min-w-0 w-full border border-border bg-background px-2 text-sm"
                value={selectedId}
                disabled={starting}
                onChange={(event) => setSelectedId(event.target.value)}
              >
                <option value="">{t("Choose a mapping")}</option>
                {mappings.map((mapping) => (
                  <option key={mapping.id} value={mapping.id}>
                    {mapping.name} · v{mapping.version}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {!canManage ? (
            <p className="text-sm text-muted-foreground">
              {t(defineText("An administrator can start table extraction runs."))}
            </p>
          ) : null}
          <div className="flex flex-wrap justify-between gap-2">
            <Button variant="outline" disabled={starting} onClick={onBack}>
              {t("Back")}
            </Button>
            {mappings.length > 0 ? (
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  disabled={loading || starting || !canManage || Boolean(error)}
                  onClick={onConfigure}
                >
                  {t("Configure mapping")}
                </Button>
                <Button
                  disabled={
                    loading ||
                    starting ||
                    !selectedId ||
                    !canManage ||
                    Boolean(error)
                  }
                  onClick={() => void start()}
                >
                  {starting ? t("Starting extraction…") : t("Start extraction")}
                </Button>
              </div>
            ) : (
              <Button
                disabled={loading || starting || !canManage || Boolean(error)}
                onClick={onConfigure}
              >
                {t("Configure mapping")}
              </Button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
