import { IconExternalLink } from "@tabler/icons-react";
import { Link } from "react-router-dom";

import type {
  ProjectDataTableSummary,
  TransformSummary,
} from "@/modules/transforms/api";

import type { ManagedPipelineRunNodeRead } from "../api";
import { InspectorHashChip, InspectorStatusPill } from "./Inspector";
import { inspectorNumberOrNull } from "./inspectorUtils";
import {
  humanAssetKind,
  humanNodeType,
  type PipelineRuntimeInput,
} from "./transformInspectorHelpers";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function OutputValue({
  transform,
  outputTable,
  projectId,
}: {
  transform: TransformSummary;
  outputTable: ProjectDataTableSummary | null;
  projectId: string;
}): React.ReactNode {
  const { t: i18nT } = useI18n();
  if (transform.output_asset_kind !== "datatable") {
    return (
      <span className="text-muted-foreground">
        {transform.output_asset_kind ?? i18nT("No output asset")}
      </span>
    );
  }
  if (outputTable) {
    return (
      <Link
        to={`/projects/${projectId}/tables/${outputTable.id}`}
        className="inline-flex items-center gap-1 text-primary hover:underline"
      >
        {outputTable.display_name}
        <IconExternalLink className="h-3 w-3" />
      </Link>
    );
  }
  if (transform.output_asset_id) {
    return <InspectorHashChip value={transform.output_asset_id} />;
  }
  return <span className="text-muted-foreground">{i18nT("Not set")}</span>;
}

export function RunSummary({
  runNode,
}: {
  runNode: ManagedPipelineRunNodeRead;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const counts = runNode.counts ?? {};
  const rows = inspectorNumberOrNull(counts.row_count);
  const inputRows = inspectorNumberOrNull(counts.input_row_count);
  const failed = inspectorNumberOrNull(counts.failed_row_count);
  const warnings = Array.isArray(counts.warnings)
    ? counts.warnings.filter(
        (value): value is { message: string } =>
          typeof value === "object" &&
          value !== null &&
          typeof (value as { message?: unknown }).message === "string",
      )
    : [];
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <InspectorStatusPill status={runNode.status} />
        {rows !== null ? (
          <span>
            {i18nRich("<tag0>{value0}</tag0> rows produced", {
              value0: rows.toLocaleString(getActiveLocale()),
              tag0: (chunks) => <strong>{chunks}</strong>,
            })}
          </span>
        ) : (
          <span className="text-muted-foreground">
            {i18nT("No output count reported")}
          </span>
        )}
        {inputRows !== null && (
          <span className="text-muted-foreground">
            {i18nRich("from <tag0> {value0} </tag0> input rows", {
              value0: inputRows.toLocaleString(getActiveLocale()),
              tag0: (chunks) => (
                <strong className="text-foreground">{chunks}</strong>
              ),
            })}
          </span>
        )}
        {failed !== null && failed > 0 && (
          <span className="text-red-700 dark:text-red-300">
            {i18nRich("· {value0} failed", {
              value0: failed.toLocaleString(getActiveLocale()),
            })}
          </span>
        )}
        <span className="text-muted-foreground">
          {i18nRich("· attempt {value0}", { value0: runNode.attempt_count })}
        </span>
      </div>
      {warnings.length > 0 && (
        <div className="max-h-32 space-y-1 overflow-auto border-l-2 border-amber-500 pl-2 text-label text-amber-900 dark:text-amber-100">
          {warnings.map((warning, index) => (
            <div key={`${warning.message}-${index}`}>{warning.message}</div>
          ))}
        </div>
      )}
    </div>
  );
}

export function PipelineRuntimeInputs({
  inputs,
}: {
  inputs: PipelineRuntimeInput[];
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="mb-3 rounded-md border selection-tint p-3 text-xs">
      <div className="font-medium">{i18nT("Pipeline runtime inputs")}</div>
      <p className="mt-1 text-muted-foreground">
        {i18nT(
          "These come from canvas arrows and are injected when this pipeline step runs.",
        )}
      </p>
      <div className="mt-2 space-y-2">
        {inputs.map((input) => (
          <div
            key={input.nodeKey}
            className="rounded-md border border-border bg-background px-3 py-2"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{input.displayName}</span>
              <code className="rounded bg-muted px-1.5 py-0.5 text-caption">
                {i18nRich('inputs[" {value0} "]', { value0: input.inputName })}
              </code>
            </div>
            <div className="mt-0.5 text-muted-foreground">
              {humanNodeType(input.nodeType)} -{" "}
              {humanAssetKind(input.assetKind)}
              {input.assetLabel
                ? i18nT("- {value0}", { value0: input.assetLabel })
                : ""}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
