import { Link } from "react-router-dom";

import { useI18n } from "@/lib/i18n";
import type { ModelRun, ModelVersion } from "./api";

/** Approval uses the model's current policy, separately from whether a run completed. */
export function ModelApprovalRequirements({ policy }: { policy: Record<string, unknown> }) {
  const { t } = useI18n();
  const thresholds = policy.metric_thresholds;
  const rules = thresholds && typeof thresholds === "object" && !Array.isArray(thresholds)
    ? Object.entries(thresholds) : [];
  return (
    <details className="mb-2 max-h-32 overflow-auto text-xs text-muted-foreground">
      <summary className="cursor-pointer">{t("Current approval requirements")}</summary>
      {rules.length === 0 ? <p className="mt-1">{t("No metric thresholds configured.")}</p> : (
        <ul className="mt-1 space-y-1">
          {rules.map(([name, rule]) => {
            const bounds = rule && typeof rule === "object" ? rule as Record<string, unknown> : {};
            return <li key={name} className="break-words">
              <span className="font-mono">{name}</span>
              {bounds.min != null ? ` ≥ ${String(bounds.min)}` : ""}
              {bounds.max != null ? ` ≤ ${String(bounds.max)}` : ""}
              {bounds.min == null && bounds.max == null ? ` · ${t("Required metric")}` : ""}
            </li>;
          })}
        </ul>
      )}
    </details>
  );
}

/** The immutable model code and input snapshots used by this run. */
export function RunConfiguration({
  projectId,
  run,
  versions,
}: {
  projectId: string;
  run: ModelRun;
  versions: ModelVersion[];
}) {
  const { t } = useI18n();
  const version = versions.find((item) => item.id === run.source_model_version_id);
  const bundle = version?.training_summary.bundle;
  const command = run.source_draft_revision
    ? null
    : bundle?.entrypoints?.[run.run_kind] ??
      (run.run_kind === "batch_predict" ? bundle?.entrypoint : null);

  return (
    <div className="space-y-2" data-testid={`run-configuration-${run.id}`}>
      <div>
        {version
          ? t("Version {value0}", { value0: version.version })
          : run.source_model_version_id ? t("Recorded model version") : t("New training run")}
        {version?.state === "candidate" ? <span className="ml-1 text-muted-foreground">· {t("Candidate")}</span> : null}
        {run.source_draft_revision ? (
          <span className="ml-1 text-muted-foreground">
            · {t("Source revision {value0}", { value0: run.source_draft_revision })}
          </span>
        ) : null}
      </div>
      {(run.input_bindings ?? []).map((binding, index) => (
        <div key={`${binding.role}-${index}`}>
          <span className="block capitalize text-muted-foreground">
            {binding.role === "evaluation" ? t("Evaluation dataset") : binding.role === "train"
              ? t("Training dataset") : binding.role === "prediction" ? t("Prediction input") : t("Supporting data")}
          </span>
          {binding.table_id ? (
            <Link className="break-words font-medium hover:underline"
              to={`/projects/${projectId}/tables/${binding.table_id}`}>
              {binding.display_name ?? t("Input table")}
            </Link>
          ) : <span className="break-words">{binding.display_name ?? t("Input video")}</span>}
          {binding.row_count != null ? (
            <span className="ml-1 text-muted-foreground">
              ({t("{value0} rows", { value0: binding.row_count })})
            </span>
          ) : null}
          {binding.transaction_id ? (
            <details className="mt-1 text-muted-foreground">
              <summary className="cursor-pointer">{t("Frozen snapshot")}</summary>
              <span className="block break-all font-mono">{binding.transaction_id}</span>
            </details>
          ) : null}
        </div>
      ))}
      <details className="max-h-48 overflow-auto text-muted-foreground">
        <summary className="cursor-pointer">{t("Metric source")}</summary>
        <p className="mt-1">
          {t("Metric names and calculations come from the model code. Succeeded means execution completed; approval checks the release policy.")}
        </p>
        {command ? <code className="mt-1 block break-all">{command.join(" ")}</code> : null}
        {run.source_model_version_id ? (
          <span className="mt-1 block break-all font-mono">{run.source_model_version_id}</span>
        ) : null}
        {version && !run.source_draft_revision ? (
          <span className="mt-1 block break-all font-mono">SHA-256: {version.artifact_sha256}</span>
        ) : null}
      </details>
    </div>
  );
}
