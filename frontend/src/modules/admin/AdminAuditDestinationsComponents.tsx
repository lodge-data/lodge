/* eslint-disable react-refresh/only-export-components */
import { IconX } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  MultiSelectPopover,
  type MultiSelectOption,
} from "@/components/ui/multi-select-popover";
import { AuthHeaderInput, SecretInput } from "./adminFormControls";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

import type { I18nContextValue, LocalizedText } from "@/lib/i18n";

export type DestinationKind = "generic" | "splunk_hec" | "elastic_ecs";
export type EventScopeMode = "all" | "selected" | "paused";

export interface AuditDestination {
  id: string;
  created_at: string;
  name: string;
  url: string;
  hmac_secret_hint: string;
  enabled: boolean;
  kind: DestinationKind;
  event_filter: string[] | null;
  auth_header_name: string | null;
  auth_header_set: boolean;
  last_delivery_at: string | null;
  last_delivery_status: string | null;
  last_delivery_http_code: number | null;
  last_error: string | null;
  /** NULL for a deployment-level destination, which only a system admin
   * may change. */
  tenant_id?: string | null;
}

export interface DestinationFormState {
  id: string | null;
  name: string;
  url: string;
  kind: DestinationKind;
  hmacSecret: string;
  enabled: boolean;
  eventScopeMode: EventScopeMode;
  eventFilter: string[];
  authHeaderName: string;
  authHeaderValue: string;
  clearAuthHeader: boolean;
  existingAuthHeaderSet: boolean;
}

export const EVENT_FILTER_OPTIONS: Array<
  Omit<MultiSelectOption, "label"> & { label: LocalizedText }
> = [
  { value: "auth.", label: defineText("Authentication") },
  { value: "admin.", label: defineText("Admin changes") },
  { value: "asset.", label: defineText("Asset lifecycle") },
  { value: "project.", label: defineText("Project activity") },
  { value: "tenant.", label: defineText("Tenant changes") },
  { value: "share.", label: defineText("Share links") },
  { value: "webhook.", label: defineText("Webhook operations") },
  { value: "backup.", label: defineText("Backups") },
  { value: "retention.", label: defineText("Retention") },
  { value: "api.", label: defineText("API access") },
  { value: "realtime.", label: defineText("Realtime collaboration") },
];

export function emptyDestinationForm(): DestinationFormState {
  return {
    id: null,
    name: "",
    url: "",
    kind: "generic",
    hmacSecret: "",
    enabled: true,
    eventScopeMode: "all",
    eventFilter: [],
    authHeaderName: "Authorization",
    authHeaderValue: "",
    clearAuthHeader: false,
    existingAuthHeaderSet: false,
  };
}

export function formFromDestination(
  destination: AuditDestination,
): DestinationFormState {
  return {
    id: destination.id,
    name: destination.name,
    url: destination.url,
    kind: destination.kind,
    hmacSecret: "",
    enabled: destination.enabled,
    eventScopeMode:
      destination.event_filter === null
        ? "all"
        : destination.event_filter.length === 0
          ? "paused"
          : "selected",
    eventFilter: destination.event_filter ?? [],
    authHeaderName: destination.auth_header_name ?? "Authorization",
    authHeaderValue: "",
    clearAuthHeader: false,
    existingAuthHeaderSet: destination.auth_header_set,
  };
}

export function destinationKindLabel(kind: DestinationKind): string {
  if (kind === "splunk_hec") return defineSourceText("Splunk HEC");
  if (kind === "elastic_ecs") return defineSourceText("Elastic ECS");
  return defineSourceText("Signed webhook");
}

export function formatDate(iso: string | null): string {
  if (!iso) return "Never";
  try {
    return new Date(iso).toLocaleString(getActiveLocale());
  } catch {
    return iso;
  }
}

export function scopeLabel(
  destination: Pick<AuditDestination, "event_filter">,
  translate: I18nContextValue["t"],
) {
  const filter = destination.event_filter;
  if (filter === null) return translate("All audit events");
  if (filter.length === 0) return translate("Muted by scope");
  const labels = new Map(
    EVENT_FILTER_OPTIONS.map((option) => [
      option.value,
      translate(option.label ?? option.value),
    ]),
  );
  return filter.map((value) => labels.get(value) ?? value).join(", ");
}

export function statusHealth(destination: AuditDestination) {
  if (!destination.enabled) return "paused";
  if (destination.last_delivery_status === "success") return "healthy";
  if (destination.last_delivery_status === "failure") return "attention";
  return "waiting";
}

export function DestinationForm({
  form,
  saving,
  onChange,
  onCancel,
  onSave,
}: {
  form: DestinationFormState;
  saving: boolean;
  onChange: (next: DestinationFormState) => void;
  onCancel: () => void;
  onSave: () => void;
}) {
  const { t: i18nT } = useI18n();
  const isEditing = form.id !== null;
  const authHint = form.existingAuthHeaderSet
    ? defineSourceText("Leave blank to keep the stored token.")
    : defineSourceText("Optional token sent in the selected auth header.");

  return (
    <div className="border-b border-border bg-background p-3">
      <div className="mb-3 flex items-center justify-between gap-2">
        <div>
          <div className="text-sm font-semibold text-foreground">
            {isEditing
              ? i18nT("Edit audit destination")
              : i18nT("Add audit destination")}
          </div>
          <div className="text-xs text-muted-foreground">
            {i18nT(
              "Configure where security audit events are streamed and which events the receiver should get.",
            )}
          </div>
        </div>
        <Button
          size="icon"
          variant="ghost"
          onClick={onCancel}
          aria-label={i18nT("Close form")}
        >
          <IconX className="h-4 w-4" />
        </Button>
      </div>
      <div className="grid gap-3 lg:grid-cols-3">
        <label className="flex flex-col gap-1 text-xs font-medium">
          {i18nT("Destination type")}
          <select
            value={form.kind}
            onChange={(event) =>
              onChange({ ...form, kind: event.target.value as DestinationKind })
            }
            className="h-9 rounded border border-border bg-background px-2 text-sm"
          >
            <option value="generic">{i18nT("Signed webhook")}</option>
            <option value="splunk_hec">{i18nT("Splunk HEC")}</option>
            <option value="elastic_ecs">{i18nT("Elastic ECS")}</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium lg:col-span-2">
          {i18nT("Name")}
          <Input
            value={form.name}
            onChange={(event) =>
              onChange({ ...form, name: event.target.value })
            }
            placeholder={i18nT("Production Splunk")}
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium lg:col-span-3">
          {i18nT("Receiver URL")}
          <Input
            value={form.url}
            onChange={(event) => onChange({ ...form, url: event.target.value })}
            placeholder="https://siem.example.com/lodge/audit"
          />
        </label>
        <div className="lg:col-span-3">
          <EventScopeSelector form={form} onChange={onChange} />
        </div>
        <div className="lg:col-span-3">
          <SecretInput
            id="audit-destination-signing-secret"
            label={
              isEditing
                ? defineSourceText("Signing secret")
                : defineSourceText("Signing secret")
            }
            value={form.hmacSecret}
            onChange={(hmacSecret) => onChange({ ...form, hmacSecret })}
            minLength={isEditing ? undefined : 16}
            placeholder={
              isEditing
                ? i18nT("Leave blank to keep the existing signing secret")
                : i18nT("Generate or paste the receiver signing secret")
            }
          />
        </div>
        <div className="lg:col-span-3">
          <AuthHeaderInput
            id="audit-destination-auth-header"
            value={form.authHeaderName}
            onChange={(authHeaderName) => onChange({ ...form, authHeaderName })}
          />
        </div>
        <div className="lg:col-span-3">
          <SecretInput
            id="audit-destination-auth-value"
            label={defineSourceText("Auth header value")}
            value={form.authHeaderValue}
            onChange={(authHeaderValue) =>
              onChange({ ...form, authHeaderValue })
            }
            placeholder={authHint}
            showGenerate={false}
          />
        </div>
        {isEditing && form.existingAuthHeaderSet ? (
          <label className="flex items-center gap-2 text-xs text-muted-foreground lg:col-span-3">
            <input
              type="checkbox"
              checked={form.clearAuthHeader}
              onChange={(event) =>
                onChange({ ...form, clearAuthHeader: event.target.checked })
              }
            />
            {i18nT("Clear the stored auth token on save")}
          </label>
        ) : null}
      </div>
      <div className="mt-3 flex justify-end gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={onCancel}
          disabled={saving}
        >
          {i18nT("Cancel")}
        </Button>
        <Button size="sm" onClick={onSave} disabled={saving}>
          {saving
            ? i18nT("Saving...")
            : isEditing
              ? i18nT("Save destination")
              : i18nT("Create destination")}
        </Button>
      </div>
    </div>
  );
}

function EventScopeSelector({
  form,
  onChange,
}: {
  form: DestinationFormState;
  onChange: (next: DestinationFormState) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="rounded border border-border bg-muted/20 p-3">
      <div className="text-xs font-medium text-foreground">
        {i18nT("Events to stream")}
      </div>
      <div className="mt-2 grid gap-2 md:grid-cols-3">
        {(["all", "selected", "paused"] as const).map((mode) => (
          <label
            key={mode}
            className="flex cursor-pointer items-start gap-2 rounded border border-border bg-background p-2 text-xs"
          >
            <input
              type="radio"
              name="audit-destination-scope"
              checked={form.eventScopeMode === mode}
              onChange={() => onChange({ ...form, eventScopeMode: mode })}
            />
            <span>
              <span className="block font-medium text-foreground">
                {mode === "all"
                  ? i18nT("All audit events")
                  : mode === "selected"
                    ? i18nT("Selected categories")
                    : i18nT("Deliver nothing")}
              </span>
              <span className="text-muted-foreground">
                {mode === "all"
                  ? i18nT("Firehose this destination.")
                  : mode === "selected"
                    ? i18nT("Use prefixes for the SIEM scope.")
                    : i18nT("Keep config but mute delivery.")}
              </span>
            </span>
          </label>
        ))}
      </div>
      {form.eventScopeMode === "selected" ? (
        <div className="mt-2 max-w-lg">
          <MultiSelectPopover
            options={EVENT_FILTER_OPTIONS.map((option) => ({
              ...option,
              label: i18nT(option.label),
            }))}
            selected={form.eventFilter}
            onChange={(eventFilter) => onChange({ ...form, eventFilter })}
            allLabel={defineSourceText("Choose categories")}
            ariaLabel={defineSourceText("Audit event categories")}
            searchPlaceholder={defineSourceText("Search audit events...")}
          />
        </div>
      ) : null}
    </div>
  );
}
