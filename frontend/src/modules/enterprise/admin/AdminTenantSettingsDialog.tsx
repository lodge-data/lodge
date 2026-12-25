import { TenantAICredits } from "./TenantAICredits";
import { TenantAIFundingWalkthrough } from "./TenantAIFundingWalkthrough";
import { TenantSMSFundingSummary } from "./TenantSMSFundingSummary";
import { QuotaInput } from "./TenantQuotaInput";
import {
  TenantSMSFundingWalkthrough,
  type SMSFundingPolicy,
} from "./TenantSMSFundingWalkthrough";
import type { ConfigResponse } from "@/modules/admin/systemConfig/types";
import { IconPlus, IconTrash } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  TenantResourceSettings,
  ResourceReadiness,
  type AIFundingPolicy,
  type ResourcePolicy,
} from "./TenantResourceSettings";

// Mirrors backend ``_FLAG_NAME_RE`` in ``modules/tenants/settings.py``:
// dot-separated lowercase segments, each segment ends with `[a-z0-9]`,
// no trailing dot/underscore. Length cap 64 enforced separately.
const FLAG_NAME_RE =
  /^[a-z](?:[a-z0-9_]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_]*[a-z0-9])?)*$/;
const MAX_FLAG_NAME_LENGTH = 64;

interface FeatureFlag {
  name: string;
  enabled: boolean;
}

interface TenantSettingsPayload {
  [key: string]: unknown;
  ai_funding?: AIFundingPolicy | null;
  sms_funding?: SMSFundingPolicy | null;
  resources?: ResourcePolicy | null;
  billing?: { monthly_price_usd: number } | null;
  description: string | null;
  max_users: number | null;
  max_projects: number | null;
  max_storage_gb: number | null;
  feature_flags: Record<string, boolean>;
}

interface AdminTenantSettingsDialogProps {
  tenantId: string;
  tenantName: string;
  open: boolean;
  onClose: () => void;
  onSaved?: () => void;
}

export function AdminTenantSettingsDialog({
  tenantId,
  tenantName,
  open,
  onClose,
  onSaved,
}: AdminTenantSettingsDialogProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const editorRef = useRef<HTMLDivElement>(null);
  const [fundingOpen, setFundingOpen] = useState(false);
  const [smsOpen, setSmsOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [description, setDescription] = useState("");
  const [originalSettings, setOriginalSettings] = useState<
    Partial<TenantSettingsPayload>
  >({});
  const [funding, setFunding] = useState<AIFundingPolicy | null>(null);
  const [monthlyPrice, setMonthlyPrice] = useState<number | null>(null);
  const [readiness, setReadiness] =
    useState<ConfigResponse["resource_readiness"]>();
  const [resourcePolicy, setResourcePolicy] = useState<ResourcePolicy | null>(
    null,
  );
  const [defaultResourcePolicy, setDefaultResourcePolicy] =
    useState<ResourcePolicy | null>(null);
  const [maxUsers, setMaxUsers] = useState<number | null>(null);
  const [maxProjects, setMaxProjects] = useState<number | null>(null);
  const [flags, setFlags] = useState<FeatureFlag[]>([]);
  const [newFlagName, setNewFlagName] = useState("");

  // Fetch settings each time the dialog opens. Without this, switching
  // between tenants without unmounting would render the prior tenant's
  // values until the user manually saved.
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    Promise.all([
      apiFetch<TenantSettingsPayload>(
        `/admin/tenants/${encodeURIComponent(tenantId)}/settings`,
      ),
      apiFetch<ConfigResponse>("/admin/config"),
    ])
      .then(([settings, config]) => {
        if (cancelled) return;
        setOriginalSettings(settings);
        setReadiness(config.resource_readiness);
        setFunding(settings.ai_funding ?? null);
        setMonthlyPrice(settings.billing?.monthly_price_usd ?? null);
        const defaults = config.editable.find(
          (item) => item.key === "default_tenant_resource_limits",
        )?.value as ResourcePolicy | null;
        setDefaultResourcePolicy(defaults ?? null);
        let resources = settings.resources ?? null;
        if (settings.max_storage_gb !== null) {
          const current = resources ??
            defaults ?? {
              allowances: [],
              max_concurrent_requests: null,
              max_concurrent_jobs: null,
            };
          const storage = current.allowances.filter(
            (item) => item.metric === "storage_bytes",
          );
          resources = {
            ...current,
            allowances: [
              ...current.allowances.filter(
                (item) => item.metric !== "storage_bytes",
              ),
              {
                metric: "storage_bytes",
                period: "total",
                limit: Math.min(
                  settings.max_storage_gb * 1024 ** 3,
                  ...storage.map((item) => item.limit),
                ),
              },
            ],
          };
        }
        setResourcePolicy(resources);
        setDescription(settings.description ?? "");
        setMaxUsers(settings.max_users);
        setMaxProjects(settings.max_projects);
        setFlags(
          Object.entries(settings.feature_flags || {}).map(
            ([name, enabled]) => ({ name, enabled }),
          ),
        );
      })
      .catch((e) => {
        if (cancelled) return;
        setError(
          e instanceof Error
            ? e.message
            : defineSourceText("Failed to load settings"),
        );
      })
      .finally(() => {
        if (cancelled) return;
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, tenantId]);

  const addFlag = () => {
    const name = newFlagName.trim().toLowerCase();
    if (name.length > MAX_FLAG_NAME_LENGTH || !FLAG_NAME_RE.test(name)) {
      toast.error(
        i18nT(
          "Flag name must be lowercase, dot-separated, alphanumeric on both ends, max 64 chars",
        ),
      );
      return;
    }
    if (flags.some((f) => f.name === name)) {
      toast.error(i18nT("That flag is already in the list"));
      return;
    }
    setFlags((prev) => [...prev, { name, enabled: true }]);
    setNewFlagName("");
  };

  const save = async () => {
    const invalid = editorRef.current?.querySelector<
      HTMLInputElement | HTMLSelectElement
    >(":invalid");
    if (invalid) {
      invalid.reportValidity();
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const flagDict: Record<string, boolean> = {};
      for (const f of flags) flagDict[f.name] = f.enabled;
      // Server treats PUT as whole-object replace. Send every field
      // (including nulls) so the user's intent is unambiguous.
      const payload: TenantSettingsPayload = {
        ...originalSettings,
        ai_funding: funding,
        resources: resourcePolicy,
        billing:
          monthlyPrice === null ? null : { monthly_price_usd: monthlyPrice },
        description: description.trim() || null,
        max_users: maxUsers,
        max_projects: maxProjects,
        max_storage_gb: null,
        feature_flags: flagDict,
      };
      await apiFetch<TenantSettingsPayload>(
        `/admin/tenants/${encodeURIComponent(tenantId)}/settings`,
        {
          method: "PUT",
          body: JSON.stringify(payload),
        },
      );
      toast.success(i18nT("Settings saved"));
      onSaved?.();
      onClose();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : defineSourceText("Save failed"),
      );
    } finally {
      setSaving(false);
    }
  };

  const applyFunding = (value: AIFundingPolicy | null) => {
    setFunding(value);
    setOriginalSettings((current) => ({ ...current, ai_funding: value }));
    onSaved?.();
  };

  if (smsOpen)
    return (
      <TenantSMSFundingWalkthrough
        tenantId={tenantId}
        tenantName={tenantName}
        onClose={() => setSmsOpen(false)}
        onSaved={(value) => {
          setOriginalSettings((current) => ({
            ...current,
            sms_funding: value,
          }));
          onSaved?.();
        }}
      />
    );
  if (fundingOpen)
    return (
      <TenantAIFundingWalkthrough
        tenantId={tenantId}
        tenantName={tenantName}
        onClose={() => setFundingOpen(false)}
        onSaved={applyFunding}
      />
    );

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <DialogContent
        className="flex max-h-[85vh] max-w-2xl flex-col"
        data-testid="tenant-settings-dialog"
      >
        <DialogHeader>
          <DialogTitle>
            {i18nT("Settings — {value0}", { value0: tenantName })}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "Quotas (None = unlimited). Feature flags are dotted names like {value0}",
              { value0: " " },
            )}
            <code>{i18nT("ingestion.parallel_uploads")}</code>.
          </DialogDescription>
        </DialogHeader>

        {loading ? (
          <div className="py-6 text-center text-xs text-muted-foreground">
            {i18nT("Loading…")}
          </div>
        ) : (
          <div
            ref={editorRef}
            className="flex min-h-0 flex-col gap-4 overflow-y-auto text-sm"
          >
            {error && (
              <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                {error}
              </div>
            )}

            <label className="flex flex-col gap-1 text-xs">
              <span className="text-muted-foreground">
                {i18nT("Description")}
              </span>
              <input
                type="text"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder={i18nT("Free-form blurb")}
                className="rounded border border-border bg-background px-2 py-1 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                data-testid="settings-description"
              />
            </label>

            <ResourceReadiness readiness={readiness} />
            <TenantAICredits tenantId={tenantId} onChanged={applyFunding} />
            <TenantResourceSettings
              onConfigureFunding={() => setFundingOpen(true)}
              monthlyPrice={monthlyPrice}
              onMonthlyPrice={setMonthlyPrice}
              funding={funding}
              policy={resourcePolicy}
              defaultPolicy={defaultResourcePolicy}
              onFunding={setFunding}
              onPolicy={setResourcePolicy}
            />
            <TenantSMSFundingSummary
              funding={originalSettings.sms_funding}
              onConfigure={() => setSmsOpen(true)}
            />
            <section className="grid grid-cols-2 gap-3 text-xs md:grid-cols-3">
              <label className="flex flex-col gap-1">
                <span className="text-muted-foreground">
                  {i18nT("Max users")}
                </span>
                <QuotaInput
                  value={maxUsers}
                  setValue={setMaxUsers}
                  testid="settings-max-users"
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-muted-foreground">
                  {i18nT("Max projects")}
                </span>
                <QuotaInput
                  value={maxProjects}
                  setValue={setMaxProjects}
                  testid="settings-max-projects"
                />
              </label>
            </section>

            <section>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {i18nRich("Feature flags ( {value0} )", {
                  value0: flags.length,
                })}
              </h3>
              <div className="rounded border border-border">
                {flags.length === 0 ? (
                  <div className="px-3 py-3 text-center text-xs text-muted-foreground">
                    {i18nT("No feature flags set.")}
                  </div>
                ) : (
                  <table className="w-full text-xs" data-testid="flags-table">
                    <tbody>
                      {flags.map((f, idx) => (
                        <tr
                          key={f.name}
                          className="border-b border-border last:border-b-0"
                        >
                          <td className="px-3 py-1.5 font-mono">{f.name}</td>
                          <td className="px-3 py-1.5">
                            <label className="flex items-center gap-2">
                              <input
                                type="checkbox"
                                checked={f.enabled}
                                onChange={(e) => {
                                  const next = [...flags];
                                  next[idx] = {
                                    ...f,
                                    enabled: e.target.checked,
                                  };
                                  setFlags(next);
                                }}
                                data-testid={`flag-${f.name}`}
                              />
                              <span className="text-muted-foreground">
                                {f.enabled
                                  ? i18nT("enabled")
                                  : i18nT("disabled")}
                              </span>
                            </label>
                          </td>
                          <td className="px-3 py-1.5 text-right">
                            <button
                              onClick={() =>
                                setFlags((prev) =>
                                  prev.filter((x) => x.name !== f.name),
                                )
                              }
                              className="text-muted-foreground hover:text-destructive"
                              title={i18nT("Remove flag")}
                            >
                              <IconTrash size={14} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
              <div className="mt-2 flex gap-2">
                <input
                  type="text"
                  value={newFlagName}
                  onChange={(e) => setNewFlagName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      addFlag();
                    }
                  }}
                  placeholder={i18nT("ingestion.parallel_uploads")}
                  className="flex-1 rounded border border-border bg-background px-2 py-1 font-mono text-xs outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
                  data-testid="settings-new-flag"
                />
                <button
                  onClick={addFlag}
                  className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover"
                  data-testid="settings-add-flag"
                >
                  <IconPlus size={12} />
                  {i18nT("Add flag")}
                </button>
              </div>
            </section>
          </div>
        )}

        <DialogFooter>
          <button
            onClick={onClose}
            disabled={saving}
            className="rounded border border-border px-3 py-1.5 text-xs hover:bg-surface-hover disabled:opacity-50"
          >
            {i18nT("Cancel")}
          </button>
          <button
            onClick={save}
            disabled={loading || saving}
            className="rounded bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            data-testid="settings-save"
          >
            {saving ? i18nT("Saving…") : i18nT("Save")}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
