import { useI18n } from "@/lib/i18n";
import { fetchModels, fetchVerifiedModelVersions } from "@/modules/models/api";
import { fetchModelRuntimeCatalog } from "@/modules/models/runtimeApi";

import { COMPACT_SELECT_CLASS } from "./inspectorConfigFields";
import { loadProjectTables } from "./pickerLoads";
import { useOnce } from "./useOnce";

/** One `<select>` over options loaded once per key, with loading, error and empty states. */
export function LoadedSelect({
  label,
  value,
  onChange,
  loading,
  failed,
  placeholder,
  emptyText,
  failedText,
  options,
}: {
  label: string;
  value: unknown;
  onChange: (next: unknown) => void;
  loading: boolean;
  failed: boolean;
  placeholder: string;
  emptyText: string;
  failedText: string;
  options: Array<{ value: string; label: string }>;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="min-w-0 space-y-1">
      <select
        aria-label={label}
        value={typeof value === "string" ? value : ""}
        disabled={loading || failed}
        onChange={(event) => onChange(event.target.value || undefined)}
        className={COMPACT_SELECT_CLASS}
      >
        <option value="">{loading ? i18nT("Loading…") : placeholder}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {failed ? (
        <p role="alert" className="text-xs text-destructive">
          {failedText}
        </p>
      ) : !loading && options.length === 0 && emptyText ? (
        <p className="text-xs text-muted-foreground">{emptyText}</p>
      ) : null}
    </div>
  );
}

export function ModelPicker({
  projectId,
  value,
  onChange,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const { data, loading, failed } = useOnce(projectId, () =>
    fetchModels(projectId),
  );
  return (
    <LoadedSelect
      label={i18nT("Model")}
      value={value}
      onChange={onChange}
      loading={loading}
      failed={failed}
      placeholder={i18nT("Choose a model")}
      emptyText={i18nT("This project has no models yet.")}
      failedText={i18nT("Could not load this project's models.")}
      options={(data ?? []).map((model) => ({
        value: model.id,
        label: model.name,
      }))}
    />
  );
}

export function ModelVersionPicker({
  modelId,
  value,
  onChange,
}: {
  modelId: string | null;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const { data, loading, failed } = useOnce(modelId, () =>
    fetchVerifiedModelVersions(modelId ?? ""),
  );
  const versions = (data ?? [])
    .filter((version) => version.state !== "retired")
    .sort((a, b) => b.version - a.version);
  return (
    <LoadedSelect
      label={i18nT("Train from version")}
      value={value}
      onChange={onChange}
      loading={loading}
      failed={failed}
      placeholder={
        modelId
          ? i18nT("Newest approved version")
          : i18nT("Choose a model first")
      }
      emptyText={modelId ? i18nT("This model has no versions yet.") : ""}
      failedText={i18nT("Could not load this model's versions.")}
      options={versions.map((version) => ({
        value: version.id,
        label: i18nT("Version {value0} ({value1})", {
          value0: version.version,
          value1:
            version.state === "approved"
              ? i18nT("approved")
              : i18nT("candidate"),
        }),
      }))}
    />
  );
}

/** Compute the chosen model can run on, as the model's runtime catalog judges it. */
export function ComputeProfilePicker({
  modelId,
  value,
  onChange,
}: {
  modelId: string | null;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const { t: i18nT } = useI18n();
  const { data, loading, failed } = useOnce(modelId, () =>
    fetchModelRuntimeCatalog(modelId ?? ""),
  );
  const options = (data?.runtimes ?? []).filter(
    (runtime) => runtime.workload === "job" && runtime.compatible,
  );
  return (
    <LoadedSelect
      label={i18nT("Compute")}
      value={value}
      onChange={onChange}
      loading={loading}
      failed={failed}
      placeholder={
        modelId ? i18nT("The model's default") : i18nT("Choose a model first")
      }
      emptyText={
        modelId
          ? i18nT("No compute this project may use can run this model.")
          : ""
      }
      failedText={i18nT("Could not load the compute this model can use.")}
      options={options.map((runtime) => ({
        value: runtime.id,
        label: runtime.display_name,
      }))}
    />
  );
}

export function DataTablePicker({
  projectId,
  value,
  onChange,
  label,
  placeholder,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
  label: string;
  /** What leaving the table unchosen means for this setting. */
  placeholder?: string;
}) {
  const { t: i18nT } = useI18n();
  const { data, loading, failed } = useOnce(projectId, () => loadProjectTables(projectId));
  return (
    <LoadedSelect
      label={label}
      value={value}
      onChange={onChange}
      loading={loading}
      failed={failed}
      placeholder={placeholder ?? i18nT("Use the previous step's table")}
      emptyText={i18nT("This project has no tables yet.")}
      failedText={i18nT("Could not load this project's tables.")}
      options={(data ?? []).map((table) => ({
        value: table.id,
        label: table.display_name,
      }))}
    />
  );
}
