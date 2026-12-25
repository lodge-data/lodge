import { useEffect, useState } from "react";
import { IconRocket } from "@tabler/icons-react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import {
  extractionScopePreview,
  type ExtractionScopeKind,
} from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import type {
  CompletenessAsset,
  CompletenessResponse,
} from "@/modules/admin/ontologyCompleteness/types";
import { defineSourceText, useI18n } from "@/lib/i18n";

import {
  DataTableStep,
  ExecutionStep,
  ReviewRow,
  ScopeStep,
  SourceTypeStep,
  type ExtractionExecutionSettingsProps,
  type ExtractionSourceType,
} from "./StartExtractionSteps";
import { DataTableExtractionReview } from "./DataTableExtractionReview";
import { extractionScopeOption } from "./StartExtractionModel";

interface StartExtractionDialogProps extends ExtractionExecutionSettingsProps {
  projectId: string;
  selectedCount: number;
  selectedDocumentIds?: string[];
  disabled: boolean;
  documentDisabled: boolean;
  onStart: (scope: ExtractionScopeKind) => void;
  onConfigureDataTable: (table: CompletenessAsset) => void;
}

export function StartExtractionDialog(props: StartExtractionDialogProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [open, setOpen] = useState(false);
  const [tableStarting, setTableStarting] = useState(false);
  const [counts, setCounts] = useState<
    Partial<Record<ExtractionScopeKind, number>>
  >({});
  const [scopeErrors, setScopeErrors] = useState<
    Partial<Record<ExtractionScopeKind, string>>
  >({});
  const [scopeLoading, setScopeLoading] = useState(false);
  const [step, setStep] = useState(0);
  const [scope, setScope] = useState<ExtractionScopeKind>("all");
  const [sourceType, setSourceType] =
    useState<ExtractionSourceType>("documents");
  const [tables, setTables] = useState<CompletenessAsset[]>([]);
  const [tableId, setTableId] = useState("");
  const [tablesLoading, setTablesLoading] = useState(true);
  const [tablesError, setTablesError] = useState<string | null>(null);
  const [tablesRetry, setTablesRetry] = useState(0);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setCounts({});
    setScopeErrors({});
    setTablesLoading(true);
    setTablesError(null);
    void apiFetch<CompletenessResponse>(
      `/admin/ontology/completeness?project_id=${props.projectId}`,
      { signal: controller.signal },
    )
      .then((result) => {
        if (controller.signal.aborted) return;
        setTablesLoading(false);
        const next = result.assets.filter(
          (asset) => asset.asset_kind === "datatable",
        );
        setTables(next);
        setTableId((current) =>
          next.some((table) => table.asset_id === current)
            ? current
            : (next[0]?.asset_id ?? ""),
        );
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        setTablesLoading(false);
        setTablesError(
          cause instanceof Error
            ? cause.message
            : defineSourceText("Failed to load tables"),
        );
      });
    return () => controller.abort();
  }, [open, props.projectId, tablesRetry]);

  useEffect(() => {
    if (!open || sourceType !== "documents") return;
    const controller = new AbortController();
    setScopeLoading(true);
    setScopeErrors((current) => ({ ...current, [scope]: undefined }));
    void extractionScopePreview({
      projectId: props.projectId,
      scopeKind: scope,
      documentIds: scope === "selected" ? props.selectedDocumentIds : undefined,
      signal: controller.signal,
    })
      .then((result) => {
        if (!controller.signal.aborted)
          setCounts((current) => ({ ...current, [scope]: result.count }));
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted)
          setScopeErrors((current) => ({
            ...current,
            [scope]:
              cause instanceof Error
                ? cause.message
                : "Could not check extraction contracts",
          }));
      })
      .finally(() => {
        if (!controller.signal.aborted) setScopeLoading(false);
      });
    return () => controller.abort();
  }, [
    open,
    sourceType,
    props.projectId,
    scope,
    props.selectedDocumentIds,
    tablesRetry,
  ]);

  const selectedOption = extractionScopeOption(scope);
  const selectedTable = tables.find((table) => table.asset_id === tableId);
  const documentSteps = [
    i18nT("Choose the source type"),
    i18nT("Choose which documents to process"),
    i18nT("Configure execution"),
    i18nT("Review before starting"),
  ];
  const tableSteps = [
    i18nT("Choose the source type"),
    i18nT("Choose a table"),
    i18nT("Review before starting"),
  ];
  const steps = sourceType === "documents" ? documentSteps : tableSteps;
  const finalStep = steps.length - 1;
  const canContinue =
    step === 0
      ? sourceType === "datatables" || !props.documentDisabled
      : sourceType === "datatables" && step === 1
        ? Boolean(selectedTable) && !tablesLoading && !tablesError
        : sourceType !== "documents" ||
          (!scopeLoading && !scopeErrors[scope] && (counts[scope] ?? 0) > 0);

  return (
    <>
      <Button
        size="sm"
        disabled={props.disabled}
        onClick={() => {
          setStep(0);
          setSourceType(props.documentDisabled ? "datatables" : "documents");
          setOpen(true);
        }}
      >
        <IconRocket className="h-4 w-4" />
        {i18nRich("New extraction run")}
      </Button>
      <ConfigurationWalkthrough
        open={open}
        onOpenChange={setOpen}
        title={i18nT("New extraction run")}
        steps={steps}
        step={step}
        canContinue={canContinue}
        busy={tableStarting}
        onBack={() => setStep((current) => current - 1)}
        onContinue={() => setStep((current) => current + 1)}
        onSubmit={() => {
          setOpen(false);
          props.onStart(scope);
        }}
        showFooter={!(sourceType === "datatables" && step === finalStep)}
        submitLabel={i18nT("Start extraction")}
        submitIcon={<IconRocket className="h-4 w-4" />}
      >
        {step === 0 ? (
          <SourceTypeStep
            value={sourceType}
            documentDisabled={props.documentDisabled}
            onChange={setSourceType}
          />
        ) : null}
        {sourceType === "documents" && step > 0 ? (
          scopeErrors[scope] ? (
            <p role="alert" className="text-xs text-destructive">
              {scopeErrors[scope]}{" "}
              <button
                type="button"
                className="underline"
                onClick={() => setTablesRetry((value) => value + 1)}
              >
                {i18nT("Retry")}
              </button>
            </p>
          ) : scopeLoading || counts[scope] == null ? (
            <p role="status" className="text-xs text-muted-foreground">
              {i18nT("Checking extraction contracts...")}
            </p>
          ) : counts[scope] === 0 ? (
            <p role="status" className="text-xs text-muted-foreground">
              {i18nT(
                "No documents have a configured, ready extraction contract in this scope. Configure a source contract before starting.",
              )}
            </p>
          ) : null
        ) : null}
        {sourceType === "documents" && step === 1 ? (
          <ScopeStep
            selectedCount={props.selectedCount}
            counts={counts}
            scope={scope}
            onScope={setScope}
          />
        ) : null}
        {sourceType === "documents" && step === 2 ? (
          <ExecutionStep {...props} />
        ) : null}
        {sourceType === "datatables" && step === 1 ? (
          <DataTableStep
            tables={tables}
            loading={tablesLoading}
            error={tablesError}
            onRetry={() => setTablesRetry((value) => value + 1)}
            value={tableId}
            onChange={setTableId}
          />
        ) : null}
        {step === finalStep && sourceType === "datatables" && selectedTable ? (
          <DataTableExtractionReview
            key={JSON.stringify([props.projectId, tableId])}
            projectId={props.projectId}
            onStartingChange={setTableStarting}
            table={selectedTable}
            onBack={() => setStep((current) => current - 1)}
            onConfigure={() => {
              setOpen(false);
              props.onConfigureDataTable(selectedTable);
            }}
            onClose={() => setOpen(false)}
          />
        ) : null}
        {step === finalStep && sourceType === "documents" ? (
          <div className="space-y-4">
            <div>
              <h3 className="text-base font-semibold">
                {i18nT("Review the extraction run")}
              </h3>
              <p className="mt-1 text-sm text-muted-foreground">
                {i18nT(
                  "The run opens in the workbench with live progress after it is queued.",
                )}
              </p>
            </div>
            <dl className="divide-y divide-border border border-border text-sm">
              <ReviewRow
                label={i18nT("Source type")}
                value={i18nT("Documents and prose")}
              />
              <ReviewRow
                label={i18nT("Scope")}
                value={selectedOption ? i18nT(selectedOption.label) : scope}
              />
              <ReviewRow
                label={i18nT("Documents with ready contracts")}
                value={String(counts[scope] ?? 0)}
              />
              <ReviewRow
                label={i18nT("Concurrency")}
                value={String(props.concurrency)}
              />
              <ReviewRow
                label={i18nT("Chunk size")}
                value={i18nT("{value0} tokens", {
                  value0: props.chunkSize,
                })}
              />
              <ReviewRow
                label={i18nT("Links")}
                value={
                  props.projectRelationships
                    ? i18nT("Project items and links")
                    : i18nT("Items only")
                }
              />
              <ReviewRow
                label={i18nT("Rate-limit stop")}
                value={props.rateStop || i18nT("Off")}
              />
            </dl>
          </div>
        ) : null}
      </ConfigurationWalkthrough>
    </>
  );
}
