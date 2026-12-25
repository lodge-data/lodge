import { IconAlertTriangle, IconArrowRight } from "@tabler/icons-react";
import { useMemo } from "react";

import {
  useOntologyVocabulary,
  type EntityTypeOption,
} from "./inspectors/ontologyVocabulary";
import { isRecord } from "./pipelineOutputPreviews";
import type { OperationTypeSummary } from "@/modules/admin/entityTypes/types";
import { StatusPill } from "@/modules/operations/OperationsRuntimeFields";
import { statusTone } from "@/modules/operations/operationsRuntimeStatus";
import { defineSourceText, useI18n } from "@/lib/i18n";

function asString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function asRecord(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {};
}

function shortId(value: unknown): string {
  const id = asString(value);
  return id ? id.slice(0, 8) : "unknown";
}

function stateLabel(
  state: string,
  entityType: EntityTypeOption | undefined,
): string {
  return (
    entityType?.states.find((candidate) => candidate.name === state)
      ?.display_name ?? state
  );
}

function StateChip({ label }: { label: string }) {
  return (
    <span className="rounded border border-border bg-muted/40 px-1.5 py-0.5 font-medium">
      {label}
    </span>
  );
}

export function OperationRunPreviewCards({
  rows,
  projectId,
}: {
  rows: Array<Record<string, unknown>>;
  projectId?: string;
}) {
  const { t: i18nT } = useI18n();
  const vocabulary = useOntologyVocabulary(projectId);
  const operationTypesById = useMemo(() => {
    const map = new Map<
      string,
      { summary: OperationTypeSummary; entityType: EntityTypeOption }
    >();
    for (const entityType of vocabulary?.entityTypes ?? []) {
      for (const operation of entityType.operations) {
        map.set(operation.id, { summary: operation, entityType });
      }
    }
    return map;
  }, [vocabulary]);
  const entityTypesByName = useMemo(
    () =>
      new Map((vocabulary?.entityTypes ?? []).map((type) => [type.name, type])),
    [vocabulary],
  );

  if (rows.length === 0) {
    return (
      <div className="rounded border border-border bg-muted/20 px-3 py-6 text-center text-sm text-muted-foreground">
        {i18nT("No operations were produced by this run.")}
      </div>
    );
  }

  return (
    <div className="max-h-[60vh] space-y-2 overflow-y-auto pr-1">
      {rows.map((row, index) => {
        const catalog = operationTypesById.get(
          asString(row.operation_type_id) ?? "",
        );
        const operationName =
          asString(row.operation_display_name) ??
          catalog?.summary.display_name ??
          asString(row.operation_name) ??
          `operation ${shortId(row.operation_type_id)}`;
        const entityTypeName =
          asString(row.target_entity_type) ??
          catalog?.summary.target_entity_type ??
          null;
        const entityType = entityTypeName
          ? entityTypesByName.get(entityTypeName)
          : catalog?.entityType;
        const entityName =
          asString(row.target_entity_name) ??
          `entity ${shortId(row.target_entity_id)}`;
        const decision = asRecord(row.policy_decision);
        const fromState =
          asString(row.from_state) ?? asString(decision.object_state) ?? null;
        const toState =
          asString(row.to_state) ?? catalog?.summary.resulting_state ?? null;
        const status = asString(row.status) ?? "draft";
        const parameters = asRecord(row.parameters);
        const parameterEntries = Object.entries(parameters);
        const error = asString(row.error);
        const requiresApproval = decision.requires_approval === true;
        return (
          <div
            key={asString(row.operation_run_id) ?? index}
            className="rounded-lg border border-border bg-background px-3 py-2.5"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold">{operationName}</span>
              <StatusPill
                label={status.replaceAll("_", " ")}
                tone={statusTone(status)}
              />
              {requiresApproval && status === "pending_approval" ? (
                <span className="text-caption text-muted-foreground">
                  {i18nT("waiting in the approvals queue")}
                </span>
              ) : null}
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
              <span className="font-medium text-foreground">{entityName}</span>
              {entityType || entityTypeName ? (
                <span>({entityType?.display_name ?? entityTypeName})</span>
              ) : null}
              {fromState || toState ? (
                <span className="ml-1 inline-flex items-center gap-1">
                  <StateChip
                    label={
                      fromState
                        ? stateLabel(fromState, entityType)
                        : defineSourceText("any state")
                    }
                  />
                  <IconArrowRight className="h-3.5 w-3.5" aria-hidden />
                  <StateChip
                    label={
                      toState
                        ? stateLabel(toState, entityType)
                        : defineSourceText("state unchanged")
                    }
                  />
                </span>
              ) : null}
            </div>
            {parameterEntries.length > 0 ? (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {parameterEntries.map(([key, value]) => (
                  <span
                    key={key}
                    className="rounded bg-muted/40 px-1.5 py-0.5 font-mono text-caption text-muted-foreground"
                  >
                    {key}:{" "}
                    {typeof value === "object"
                      ? JSON.stringify(value)
                      : String(value)}
                  </span>
                ))}
              </div>
            ) : null}
            {error ? (
              <div className="mt-2 flex items-start gap-1.5 text-xs text-destructive">
                <IconAlertTriangle
                  className="mt-0.5 h-3.5 w-3.5 shrink-0"
                  aria-hidden
                />
                <span>{error}</span>
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
