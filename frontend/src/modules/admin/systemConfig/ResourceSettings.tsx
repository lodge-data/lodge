import { useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { getActiveLocale, localizeText, useI18n } from "@/lib/i18n";
import {
  AIFundingSettings,
  ResourcePolicySettings,
  ResourceReadiness,
  type AIFundingPolicy,
  type ResourcePolicy,
} from "@/modules/enterprise/admin/TenantResourceSettings";
import type { ConfigResponse, EditableSetting } from "./types";
import { RESOURCE_METRICS } from "@/modules/enterprise/admin/resourceMetrics";

type PolicyKey =
  | "deployment_resource_limits"
  | "default_tenant_resource_limits"
  | "default_tenant_ai_funding";

export function ResourceSettings({
  settings,
  usage,
  readiness,
  onSaved,
}: {
  settings: EditableSetting[];
  usage: NonNullable<ConfigResponse["resource_usage"]>;
  readiness: ConfigResponse["resource_readiness"];
  onSaved: () => Promise<void>;
}) {
  const { t } = useI18n();
  const number = new Intl.NumberFormat(getActiveLocale(), {
    maximumFractionDigits: 9,
  });
  const [savingMetering, setSavingMetering] = useState(false);
  const [scope, setScope] = useState<PolicyKey>("deployment_resource_limits");
  const current =
    settings.find((setting) => setting.key === scope)?.value ?? null;
  return (
    <div className="max-w-3xl space-y-3 p-3">
      <ResourceReadiness readiness={readiness} />
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={Boolean(
            settings.find((item) => item.key === "metering_enabled")?.value,
          )}
          disabled={savingMetering}
          onChange={async (event) => {
            const enabled = event.target.checked;
            setSavingMetering(true);
            try {
              await apiFetch("/admin/config", {
                method: "PATCH",
                body: JSON.stringify({
                  key: "metering_enabled",
                  value: enabled,
                }),
              });
              await onSaved();
            } catch (error) {
              toast.error(
                error instanceof Error
                  ? error.message
                  : t("Unable to save resource settings"),
              );
            } finally {
              setSavingMetering(false);
            }
          }}
        />
        {t("Collect usage even without configured limits")}
      </label>

      <label className="flex items-center justify-between gap-3 text-sm">
        {t("Configure limits for")}
        <select
          className="rounded border border-border bg-background px-2 py-1"
          value={scope}
          onChange={(event) => setScope(event.target.value as PolicyKey)}
        >
          <option value="deployment_resource_limits">
            {t("Entire deployment")}
          </option>
          <option value="default_tenant_resource_limits">
            {t("Tenant defaults")}
          </option>
          <option value="default_tenant_ai_funding">
            {t("Default included AI")}
          </option>
        </select>
      </label>
      <p className="text-xs text-muted-foreground">
        {t(
          "Deployment limits apply across all tenants. Tenant overrides replace tenant defaults and remain subject to deployment limits.",
        )}
      </p>
      {scope === "deployment_resource_limits" && usage.length > 0 && (
        <div className="max-h-56 overflow-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr>
                <th>{t("Resource")}</th>
                <th>{t("Used")}</th>
                <th>{t("Remaining")}</th>
              </tr>
            </thead>
            <tbody>
              {usage.map((row) => {
                const resource = RESOURCE_METRICS.find(
                  (item) => item.metric === row.metric,
                );
                const unit = resource?.unit ?? 1;
                return (
                  <tr
                    key={`${row.metric}:${row.period}`}
                    className="border-t border-border"
                  >
                    <td className="py-1">
                      {resource ? localizeText(resource.label) : row.metric} ·{" "}
                      {t(
                        row.period === "hourly"
                          ? "Hourly"
                          : row.period === "daily"
                            ? "Daily"
                            : row.period === "monthly"
                              ? "Monthly"
                              : "Lifetime",
                      )}
                    </td>
                    <td>
                      {row.used === null
                        ? t("Not measured")
                        : number.format(row.used / unit)}
                    </td>
                    <td>
                      {row.limit === null
                        ? t("No limit")
                        : row.remaining === null
                          ? t("Not measured")
                          : number.format(row.remaining / unit)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <PolicyEditor
        key={`${scope}:${JSON.stringify(current)}`}
        policyKey={scope}
        initial={current as ResourcePolicy | AIFundingPolicy | null}
        onSaved={onSaved}
      />
    </div>
  );
}

function PolicyEditor({
  policyKey,
  initial,
  onSaved,
}: {
  policyKey: PolicyKey;
  initial: ResourcePolicy | AIFundingPolicy | null;
  onSaved: () => Promise<void>;
}) {
  const { t } = useI18n();
  const [value, setValue] = useState(initial);
  const [saving, setSaving] = useState(false);
  return (
    <form
      className="space-y-3"
      onSubmit={async (event) => {
        event.preventDefault();
        setSaving(true);
        try {
          await apiFetch("/admin/config", {
            method: "PATCH",
            body: JSON.stringify({ key: policyKey, value }),
          });
          await onSaved();
          toast.success(t("Resource settings saved"));
        } catch (error) {
          toast.error(
            error instanceof Error
              ? error.message
              : t("Unable to save resource settings"),
          );
        } finally {
          setSaving(false);
        }
      }}
    >
      <fieldset disabled={saving} className="space-y-3">
        {policyKey === "default_tenant_ai_funding" ? (
          <AIFundingSettings
            funding={value as AIFundingPolicy | null}
            onFunding={setValue}
          />
        ) : (
          <ResourcePolicySettings
            policy={value as ResourcePolicy | null}
            onPolicy={setValue}
            priced={policyKey !== "deployment_resource_limits"}
          />
        )}
        <button
          type="submit"
          className="rounded border border-border bg-primary px-3 py-1 text-sm text-primary-foreground"
        >
          {saving ? t("Saving…") : t("Save limits")}
        </button>
      </fieldset>
    </form>
  );
}
