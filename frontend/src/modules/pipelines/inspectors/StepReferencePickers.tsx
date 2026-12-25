import { apiFetch } from "@/api/client";
import { ApiRequestError } from "@/api/response";
import { useI18n } from "@/lib/i18n";
import { listTabularOntologyMappings } from "@/modules/tabular-ontology/api";

import { ComputeProfilePicker, LoadedSelect } from "./ModelTrainingPickers";
import { loadProjectTables, loadProjectVersions } from "./pickerLoads";
import { useOnce } from "./useOnce";

/**
 * Pickers for the settings that name another Lodge object by id: a model
 * version, a mapping, a quality rule, a webhook, an alert channel, a set of
 * tables. Each shows the object's name, never its id.
 */

interface PickerProps {
  value: unknown;
  onChange: (next: unknown) => void;
  /** What leaving the setting empty means, when the schema says. */
  emptyLabel?: string;
}

/** An approved version of any model in the project, named by model and version. */
export function ApprovedModelVersionPicker({
  projectId,
  value,
  onChange,
  emptyLabel,
}: PickerProps & { projectId: string }) {
  const { t: i18nT } = useI18n();
  const { data, loading, failed } = useOnce(projectId, () => loadProjectVersions(projectId));
  const options = (data ?? [])
    .filter(({ version }) => version.state === "approved" || version.id === value)
    .sort(
      (a, b) =>
        a.model.name.localeCompare(b.model.name) || b.version.version - a.version.version,
    )
    .map(({ model, version }) => ({
      value: version.id,
      label:
        version.state === "approved"
          ? i18nT("{value0}, version {value1}", {
              value0: model.name,
              value1: version.version,
            })
          : i18nT("{value0}, version {value1} (no longer approved)", {
              value0: model.name,
              value1: version.version,
            }),
    }));
  return (
    <LoadedSelect
      label={i18nT("Model version")}
      value={value}
      onChange={onChange}
      loading={loading}
      failed={failed}
      placeholder={emptyLabel ?? i18nT("Choose an approved model version")}
      emptyText={i18nT("No model in this project has an approved version yet.")}
      failedText={i18nT("Could not load this project's models.")}
      options={options}
    />
  );
}

/** Compute for the model whose version the step runs. */
export function VersionComputeProfilePicker({
  projectId,
  versionId,
  value,
  onChange,
}: PickerProps & { projectId: string; versionId: string | null }) {
  const { data } = useOnce(versionId ? projectId : null, () => loadProjectVersions(projectId));
  const modelId =
    (data ?? []).find(({ version }) => version.id === versionId)?.model.id ?? null;
  return <ComputeProfilePicker modelId={modelId} value={value} onChange={onChange} />;
}

export function MappingTemplatePicker({
  projectId,
  value,
  onChange,
  emptyLabel,
}: PickerProps & { projectId: string }) {
  const { t: i18nT } = useI18n();
  const { data, loading, failed } = useOnce(projectId, () =>
    listTabularOntologyMappings(projectId),
  );
  const options = (data ?? [])
    .filter((mapping) => mapping.status !== "purged")
    .map((mapping) => ({
      value: mapping.id,
      label:
        mapping.status === "active"
          ? mapping.name
          : i18nT("{value0} ({value1})", { value0: mapping.name, value1: mapping.status }),
    }));
  return (
    <LoadedSelect
      label={i18nT("Ontology mapping")}
      value={value}
      onChange={onChange}
      loading={loading}
      failed={failed}
      placeholder={emptyLabel ?? i18nT("Do not map predictions")}
      emptyText={i18nT("This project has no ontology mappings yet.")}
      failedText={i18nT("Could not load this project's ontology mappings.")}
      options={options}
    />
  );
}

interface NamedRow {
  id: string;
  name: string;
  enabled: boolean;
}

/** A list the caller's role may not read, told apart from a failed load. */
async function readableList<T>(load: () => Promise<T[]>): Promise<T[] | "forbidden"> {
  try {
    return await load();
  } catch (err) {
    if (err instanceof ApiRequestError && err.status === 403) return "forbidden";
    throw err;
  }
}

/**
 * One select over an admin-managed list. A member whose role cannot read the
 * list is told which permission choosing needs, instead of seeing a failure.
 */
function PermissionedListSelect<T extends NamedRow>({
  loadKey,
  load,
  label,
  value,
  onChange,
  placeholder,
  emptyText,
  failedText,
  forbiddenText,
  rowLabel = (row) => row.name,
}: Omit<PickerProps, "emptyLabel"> & {
  loadKey: string;
  load: () => Promise<T[]>;
  label: string;
  placeholder: string;
  emptyText: string;
  failedText: string;
  forbiddenText: string;
  rowLabel?: (row: T) => string;
}) {
  const { t: i18nT } = useI18n();
  const { data, loading, failed } = useOnce(loadKey, () => readableList(load));
  if (data === "forbidden") {
    const chosen = typeof value === "string" && value !== "";
    return (
      <p className="text-xs text-muted-foreground">
        {chosen ? `${i18nT("One is chosen.")} ${forbiddenText}` : forbiddenText}
      </p>
    );
  }
  return (
    <LoadedSelect
      label={label}
      value={value}
      onChange={onChange}
      loading={loading}
      failed={failed}
      placeholder={placeholder}
      emptyText={emptyText}
      failedText={failedText}
      options={(data ?? []).map((row) => ({
        value: row.id,
        label: row.enabled
          ? rowLabel(row)
          : i18nT("{value0} (off)", { value0: rowLabel(row) }),
      }))}
    />
  );
}

interface QualityRuleRow extends NamedRow {
  asset_name: string | null;
}

export function QualityRulePicker({ value, onChange, emptyLabel }: PickerProps) {
  const { t: i18nT } = useI18n();
  return (
    <PermissionedListSelect<QualityRuleRow>
      loadKey="quality-rules"
      load={async () =>
        (await apiFetch<{ rules: QualityRuleRow[] }>("/admin/quality-rules")).rules
      }
      rowLabel={(rule) =>
        rule.asset_name
          ? i18nT("{value0} on {value1}", { value0: rule.name, value1: rule.asset_name })
          : rule.name
      }
      label={i18nT("Quality rule")}
      value={value}
      onChange={onChange}
      placeholder={emptyLabel ?? i18nT("Choose a quality rule")}
      emptyText={i18nT("No quality rules exist yet.")}
      failedText={i18nT("Could not load quality rules.")}
      forbiddenText={i18nT("Choosing a quality rule needs permission to manage the ontology.")}
    />
  );
}

interface WebhookRow extends NamedRow {
  project_id: string | null;
}

export function WebhookSubscriptionPicker({
  projectId,
  value,
  onChange,
  emptyLabel,
}: PickerProps & { projectId: string }) {
  const { t: i18nT } = useI18n();
  return (
    <PermissionedListSelect<WebhookRow>
      loadKey={`webhooks:${projectId}`}
      load={async () =>
        // A webhook without a project serves every project; one with a project serves only it.
        (await apiFetch<WebhookRow[]>("/webhook-subscriptions")).filter(
          (webhook) => webhook.project_id === null || webhook.project_id === projectId,
        )
      }
      label={i18nT("Webhook")}
      value={value}
      onChange={onChange}
      placeholder={emptyLabel ?? i18nT("Choose a webhook")}
      emptyText={i18nT("No webhooks are set up for this project.")}
      failedText={i18nT("Could not load webhooks.")}
      forbiddenText={i18nT("Choosing a webhook needs permission to manage integrations.")}
    />
  );
}

export function AlertChannelPicker({ value, onChange, emptyLabel }: PickerProps) {
  const { t: i18nT } = useI18n();
  return (
    <PermissionedListSelect<NamedRow>
      loadKey="alert-channels"
      load={async () =>
        (await apiFetch<{ channels: NamedRow[] }>("/admin/alert-channels")).channels
      }
      label={i18nT("Alert channel")}
      value={value}
      onChange={onChange}
      placeholder={emptyLabel ?? i18nT("No alert channel")}
      emptyText={i18nT("No alert channels are set up.")}
      failedText={i18nT("Could not load alert channels.")}
      forbiddenText={i18nT("Choosing an alert channel needs permission to manage communications.")}
    />
  );
}

/** Several of the project's tables. None chosen means every upstream table. */
export function DataTablesPicker({
  projectId,
  value,
  onChange,
}: PickerProps & { projectId: string }) {
  const { t: i18nT } = useI18n();
  const { data, loading, failed } = useOnce(projectId, () => loadProjectTables(projectId));
  if (loading) return <p className="text-xs text-muted-foreground">{i18nT("Loading…")}</p>;
  if (failed) {
    return (
      <p role="alert" className="text-xs text-destructive">
        {i18nT("Could not load this project's tables.")}
      </p>
    );
  }
  const tables = data ?? [];
  if (tables.length === 0) {
    return <p className="text-xs text-muted-foreground">{i18nT("This project has no tables yet.")}</p>;
  }
  const saved = Array.isArray(value)
    ? value.filter((id): id is string => typeof id === "string")
    : [];
  const existing = new Set(tables.map((table) => table.id));
  const chosen = new Set(saved.filter((id) => existing.has(id)));
  const missing = saved.length - chosen.size;
  function toggle(id: string) {
    const next = new Set(chosen);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onChange(next.size > 0 ? [...next] : undefined);
  }
  return (
    <div className="max-h-48 space-y-0.5 overflow-y-auto rounded border border-input p-1.5">
      {tables.map((table) => (
        <label
          key={table.id}
          className="flex min-w-0 cursor-pointer items-center gap-2 rounded px-1 py-0.5 text-xs hover:bg-surface-hover"
        >
          <input
            type="checkbox"
            checked={chosen.has(table.id)}
            onChange={() => toggle(table.id)}
          />
          <span className="min-w-0 break-words">{table.display_name}</span>
        </label>
      ))}
      {missing > 0 ? (
        <p className="px-1 text-xs text-muted-foreground">
          {i18nT("{value0} chosen tables no longer exist. Changing the selection removes them.", {
            value0: missing,
          })}
        </p>
      ) : null}
    </div>
  );
}
