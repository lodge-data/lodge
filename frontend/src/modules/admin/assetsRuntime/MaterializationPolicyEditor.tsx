import { IconDeviceFloppy, IconLoader2 } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { formatMinutes, humanizeIdentifier } from "./formatters";
import type { MaterializationPolicy } from "./types";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

const DOWNSTREAM_POLICY_OPTIONS = [
  { value: "", label: defineText("Immediate") },
  { value: "pipeline_deferred", label: defineText("Pipeline deferred") },
  { value: "manual", label: defineText("Manual only") },
] as const;

export function MaterializationPolicyEditor({
  assetKey,
  policy,
  onPolicyChange,
}: {
  assetKey: string;
  policy: MaterializationPolicy;
  onPolicyChange: (policy: MaterializationPolicy) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [enabled, setEnabled] = useState(policy.enabled);
  const [minutes, setMinutes] = useState(
    policy.freshness_sla_minutes === null
      ? ""
      : String(policy.freshness_sla_minutes),
  );
  const [downstreamPolicy, setDownstreamPolicy] = useState(
    policy.downstream_policy ?? "",
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setEnabled(policy.enabled);
    setMinutes(
      policy.freshness_sla_minutes === null
        ? ""
        : String(policy.freshness_sla_minutes),
    );
    setDownstreamPolicy(policy.downstream_policy ?? "");
  }, [policy]);

  const dirty =
    enabled !== policy.enabled ||
    (minutes === "" ? null : Number(minutes)) !==
      policy.freshness_sla_minutes ||
    downstreamPolicy !== (policy.downstream_policy ?? "");

  async function savePolicy() {
    const parsed = minutes === "" ? null : Number(minutes);
    if (parsed !== null && (!Number.isInteger(parsed) || parsed < 1)) {
      setError(defineSourceText("Freshness SLA must be a positive whole number of minutes."));
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const updated = await apiFetch<MaterializationPolicy>(
        `/admin/assets/${encodeURIComponent(assetKey)}/policy`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            enabled,
            freshness_sla_minutes: parsed,
            downstream_policy:
              downstreamPolicy === "" ? null : downstreamPolicy,
          }),
        },
      );
      onPolicyChange(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to save policy"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      className="border-border bg-background rounded border px-2 py-2"
      data-testid={`asset-policy-${assetKey}`}
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <div>
          <div className="text-muted-foreground text-caption font-medium uppercase tracking-wide">
            {i18nT("Automatic runs")}
          </div>
          <div className="text-muted-foreground text-caption">
            {i18nT("Freshness target: {value0} {value1}", {
              value0: " ",
              value1: formatMinutes(policy.effective_freshness_sla_minutes),
            })}
          </div>
          <div className="text-muted-foreground text-caption">
            {i18nT("Dependent jobs: {value0} {value1}", {
              value0: " ",
              value1: humanizeIdentifier(policy.effective_downstream_policy),
            })}
          </div>
        </div>
        <button
          type="button"
          onClick={savePolicy}
          disabled={!dirty || saving}
          className="border-border hover:bg-surface-hover flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption disabled:opacity-50"
          data-testid={`asset-policy-save-${assetKey}`}
        >
          {saving ? (
            <IconLoader2 size={10} className="animate-spin" />
          ) : (
            <IconDeviceFloppy size={10} />
          )}{" "}
          {i18nRich("Save")}
        </button>
      </div>
      <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_9rem]">
        <label className="flex items-center gap-2 text-caption">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(event) => setEnabled(event.target.checked)}
            className="h-3.5 w-3.5"
            data-testid={`asset-policy-enabled-${assetKey}`}
          />
          <span>{i18nT("Run automatically when inputs change")}</span>
        </label>
        <label className="flex flex-col gap-1 text-caption">
          <span className="text-muted-foreground">
            {i18nT("Freshness target in minutes")}
          </span>
          <input
            type="number"
            min={1}
            step={1}
            value={minutes}
            onChange={(event) => setMinutes(event.target.value)}
            placeholder={
              policy.default_freshness_sla_minutes === null
                ? i18nT("none")
                : String(policy.default_freshness_sla_minutes)
            }
            className="border-border bg-background rounded border px-2 py-1 text-caption"
            data-testid={`asset-policy-minutes-${assetKey}`}
          />
        </label>
        <label className="flex flex-col gap-1 text-caption sm:col-span-2">
          <span className="text-muted-foreground">
            {i18nT("Dependent job handling")}
          </span>
          <select
            value={downstreamPolicy}
            onChange={(event) => setDownstreamPolicy(event.target.value)}
            className="border-border bg-background rounded border px-2 py-1 text-caption"
            data-testid={`asset-policy-downstream-${assetKey}`}
          >
            {DOWNSTREAM_POLICY_OPTIONS.map((option) => (
              <option key={option.value || "immediate"} value={option.value}>
                {i18nT(option.label)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="text-muted-foreground mt-1 text-caption">
        {i18nT("Default freshness target: {value0} {value1}", {
          value0: " ",
          value1: formatMinutes(policy.default_freshness_sla_minutes),
        })}
      </div>
      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive mt-2 rounded border px-2 py-1 text-caption">
          {error}
        </div>
      )}
    </div>
  );
}
