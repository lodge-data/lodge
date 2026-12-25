import { TransformInputsEditor } from "../TransformInputsEditor";
import type {
  TransformInput,
  TransformInputIssue,
  TransformSummary,
} from "../api";
import { formatTransformInputLabel } from "../inputLabels";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export function TransformMetadataSidebar({
  transform,
  inputIssues,
  onTransformUpdated,
  onRefreshInputIssues,
}: {
  transform: TransformSummary;
  inputIssues: TransformInputIssue[];
  onTransformUpdated: (updated: TransformSummary) => void;
  onRefreshInputIssues: (transformId: string) => void;
}) {
  return (
    <aside className="flex flex-col gap-3 text-sm">
      <MetadataField
        label={defineSourceText("Last run")}
        value={
          transform.last_run_at
            ? new Date(transform.last_run_at).toLocaleString(getActiveLocale())
            : defineSourceText("Never")
        }
      />
      <MetadataField
        label={defineSourceText("Schedule")}
        value={transform.schedule_cron ?? defineSourceText("None")}
      />
      <MetadataField
        label={defineSourceText("Auto-rerun")}
        value={transform.auto_rerun_on_upstream ? defineSourceText("Yes") : defineSourceText("No")}
      />
      <MetadataField
        label={defineSourceText("Published")}
        value={
          transform.published_version_id
            ? transform.published_at
              ? new Date(transform.published_at).toLocaleString(
                  getActiveLocale(),
                )
              : defineSourceText("Pinned")
            : defineSourceText("No pinned version")
        }
      />
      <MetadataField label={defineSourceText("Operation")} value={transform.operation_kind} />
      <MetadataField
        label={defineSourceText("Inputs")}
        value={
          transform.inputs.length === 0
            ? defineSourceText("None")
            : transform.inputs.map(formatTransformInputLabel).join(", ")
        }
      />
      {transform.inputs.some(isDocumentQueryInput) && (
        <MetadataField
          label={defineSourceText("Document inputs")}
          value={defineSourceText("Query inputs arrive as DataFrames with content, text, metadata_json, and connector_id columns.")}
        />
      )}
      <div className="border-border border-b pb-3 last:border-b-0">
        <TransformInputsEditor
          transform={transform}
          onTransformUpdated={(updated) => {
            onTransformUpdated(updated);
            onRefreshInputIssues(updated.id);
          }}
          compact
        />
      </div>
      {inputIssues.length > 0 && (
        <InputIssuesList transform={transform} inputIssues={inputIssues} />
      )}
    </aside>
  );
}

function InputIssuesList({
  transform,
  inputIssues,
}: {
  transform: TransformSummary;
  inputIssues: TransformInputIssue[];
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="rounded border border-destructive/40 bg-destructive/10 p-2 text-caption text-destructive"
      role="alert"
    >
      <div className="mb-1 font-semibold uppercase tracking-wide">
        {i18nT("{value0} input {value1} {value2}", {
          value0: inputIssues.length,
          value1: " ",
          value2: inputIssues.length === 1 ? i18nT("issue") : i18nT("issues"),
        })}
      </div>
      <ul className="space-y-0.5">
        {inputIssues.map((issue) => {
          const inputName =
            transform.inputs[issue.index]?.name ?? `inputs[${issue.index}]`;
          return (
            <li key={`${issue.index}-${issue.code}`} className="flex gap-1.5">
              <span className="font-mono">{inputName}</span>
              <span className="text-muted-foreground">— {issue.message}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function MetadataField({ label, value }: { label: string; value: string }) {
  return (
    <div className="border-border flex flex-col gap-1 border-b pb-3 last:border-b-0">
      <div className="text-muted-foreground text-caption">{label}</div>
      <div className="break-words">{value}</div>
    </div>
  );
}

function isDocumentQueryInput(input: TransformInput) {
  return input.kind === "document" && (input.mode === "query" || !!input.where);
}
