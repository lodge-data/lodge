import {
  IconArchive,
  IconDatabaseOff,
  IconPlus,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { formatTimestamp } from "@/lib/formatTimestamp";
import type { AssetKind } from "@/modules/workspace/api";
import { useAssetManifest } from "@/modules/workspace/useManifest";
import { useConfirm } from "@/providers/ConfirmProvider";
import { assetKindLabel } from "./adminAssetKinds";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

/** Mirrors backend/api/admin_retention_policies.py:RetentionPolicyRead. */
interface RetentionPolicy {
  id: string;
  asset_kind: AssetKind;
  archive_after_days: number;
  enabled: boolean;
  description: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
  last_applied_at: string | null;
  last_archived_count: number;
}

interface ApplyResponse {
  policy_id: string;
  asset_kind: AssetKind;
  cutoff: string;
  archived_count: number;
  capped: boolean;
}

interface CreateFormState {
  asset_kind: AssetKind;
  archive_after_days: string;
  description: LocalizedText;
  enabled: boolean;
}

const INITIAL_FORM: CreateFormState = {
  asset_kind: "document",
  archive_after_days: "365",
  description: "",
  enabled: true,
};

function pluralize(count: number, singular: string, plural = `${singular}s`) {
  return `${count} ${count === 1 ? singular : plural}`;
}

function formatDays(days: number): string {
  if (days % 365 === 0) return `${days / 365}y`;
  if (days % 30 === 0) return `${days / 30}mo`;
  return `${days}d`;
}

function statusTone(policy: RetentionPolicy): {
  label: LocalizedText;
  className: string;
} {
  if (!policy.enabled) {
    return {
      label: defineText("Paused"),
      className: "border-border bg-muted text-muted-foreground",
    };
  }
  if (policy.last_archived_count >= 2000) {
    return {
      label: defineText("Backlog"),
      className:
        "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    };
  }
  return {
    label: defineText("Active"),
    className:
      "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  };
}

export function AdminRetentionPolicies() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const { assets, isLoading: assetsLoading } = useAssetManifest();
  const [policies, setPolicies] = useState<RetentionPolicy[]>([]);
  const [loading, setLoading] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState<CreateFormState>(INITIAL_FORM);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<RetentionPolicy[]>(
        "/admin/retention-policies",
      );
      setPolicies(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const assetOptions = useMemo(() => {
    if (!assets) return [];
    return assets
      .filter((asset) => asset.is_project_scoped)
      .sort((a, b) => a.display_name.localeCompare(b.display_name));
  }, [assets]);

  useEffect(() => {
    if (!assetOptions.length) return;
    if (!assetOptions.some((asset) => asset.kind === form.asset_kind)) {
      setForm((current) => ({
        ...current,
        asset_kind: assetOptions[0].kind as AssetKind,
      }));
    }
  }, [assetOptions, form.asset_kind]);

  const enabledPolicies = policies.filter((policy) => policy.enabled);
  const lastAppliedAt = policies
    .map((policy) => policy.last_applied_at)
    .filter((value): value is string => Boolean(value))
    .sort()
    .at(-1);
  const lastArchived = policies.reduce(
    (sum, policy) => sum + policy.last_archived_count,
    0,
  );
  const backlogKinds = policies.filter(
    (policy) => policy.enabled && policy.last_archived_count >= 2000,
  );

  const createPolicy = async () => {
    setError(null);
    const days = Number(form.archive_after_days);
    if (!Number.isInteger(days) || days < 1 || days > 3650) {
      setError(defineSourceText("archive_after_days must be an integer between 1 and 3650"));
      return;
    }
    try {
      await apiFetch("/admin/retention-policies", {
        method: "POST",
        body: JSON.stringify({
          asset_kind: form.asset_kind,
          archive_after_days: days,
          description: i18nT(form.description).trim() || null,
          enabled: form.enabled,
        }),
      });
      setForm(INITIAL_FORM);
      setShowCreate(false);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Create failed"));
    }
  };

  const toggleEnabled = async (policy: RetentionPolicy) => {
    try {
      await apiFetch(`/admin/retention-policies/${policy.id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !policy.enabled }),
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Update failed"));
    }
  };

  const deletePolicy = async (policy: RetentionPolicy) => {
    if (
      !(await confirm({
        title: defineText("Delete retention policy for {value0}?", {
          value0: assetKindLabel(policy.asset_kind),
        }),
        description: i18nT(
          "Existing archived rows stay archived; new rows of this kind will no longer be archived on schedule.",
        ),
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/admin/retention-policies/${policy.id}`, {
        method: "DELETE",
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Delete failed"));
    }
  };

  const applyPolicy = async (policy: RetentionPolicy) => {
    if (
      !(await confirm({
        title: defineText("Archive old {value0} records now?", {
          value0: assetKindLabel(policy.asset_kind),
        }),
        description: defineText(
          "Archives records untouched for {value0} days. This is reversible and capped per run; destructive deletion remains separate.",
          { value0: policy.archive_after_days },
        ),
        confirmLabel: i18nT("Apply now"),
        variant: "default",
      }))
    ) {
      return;
    }
    try {
      const result = await apiFetch<ApplyResponse>(
        `/admin/retention-policies/${policy.id}/apply`,
        { method: "POST" },
      );
      toast.success(
        i18nT("Archived {value0} {value1} row(s){value2}", {
          value0: result.archived_count,
          value1: result.asset_kind,
          value2: result.capped ? i18nT(" (capped at run limit)") : "",
        }),
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Apply failed"));
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconArchive className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Retention Policies")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={() => setShowCreate((v) => !v)}
          >
            <IconPlus className="mr-1 h-3.5 w-3.5" />
            {i18nT("Add policy")}
          </Button>
          <button
            onClick={load}
            disabled={loading}
            className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs hover:bg-surface-hover disabled:opacity-50"
          >
            <IconRefresh size={12} className={loading ? "animate-spin" : ""} />
            {i18nT("Refresh")}
          </button>
        </div>
      </div>
      <Separator />

      <div className="grid gap-3 border-b border-border bg-muted/20 p-3 lg:grid-cols-[1.2fr_1fr]">
        <div className="space-y-2">
          <div className="text-sm font-medium text-foreground">
            {i18nT("Active assets become archived before anything is deleted.")}
          </div>
          <div className="text-xs leading-5 text-muted-foreground">
            {i18nT(
              "Policies apply a reversible archive marker to old records by asset type. Deleted-document cleanup is the separate destructive step that removes already deleted documents after the configured hard-delete window.",
            )}
          </div>
          <div className="flex flex-wrap gap-2 text-xs">
            <Badge variant="outline">{i18nT("1. Active")}</Badge>
            <Badge variant="outline">{i18nT("2. Archived")}</Badge>
            <Badge variant="outline">
              {i18nT("3. Deleted documents purged")}
            </Badge>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4 lg:grid-cols-2 xl:grid-cols-4">
          <SummaryTile label={defineSourceText("Policies")} value={String(policies.length)} />
          <SummaryTile label={defineSourceText("Enabled")} value={String(enabledPolicies.length)} />
          <SummaryTile
            label={defineSourceText("Last run")}
            value={formatTimestamp(lastAppliedAt)}
          />
          <SummaryTile label={defineSourceText("Last batch")} value={String(lastArchived)} />
        </div>
      </div>

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {showCreate && (
        <div className="m-3 rounded border border-border bg-card p-3">
          <h2 className="mb-3 text-sm font-semibold">
            {i18nT("New retention policy")}
          </h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs">
              <span className="text-muted-foreground">
                {i18nT("Asset kind")}
              </span>
              <select
                id="retention-asset-kind"
                className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                disabled={assetsLoading || assetOptions.length === 0}
                value={form.asset_kind}
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    asset_kind: event.target.value as AssetKind,
                  }))
                }
              >
                {assetOptions.map((asset) => (
                  <option key={asset.kind} value={asset.kind}>
                    {asset.display_name}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs">
              <span className="text-muted-foreground">
                {i18nT("Archive after (days)")}
              </span>
              <input
                type="number"
                min={1}
                max={3650}
                value={form.archive_after_days}
                onChange={(e) =>
                  setForm((f) => ({ ...f, archive_after_days: e.target.value }))
                }
                className="rounded border border-border bg-background px-2 py-1 text-sm"
              />
            </label>
            <label className="col-span-full flex flex-col gap-1 text-xs">
              <span className="text-muted-foreground">
                {i18nT("Description (optional)")}
              </span>
              <input
                type="text"
                maxLength={512}
                value={i18nT(form.description)}
                onChange={(e) =>
                  setForm((f) => ({ ...f, description: e.target.value }))
                }
                placeholder={i18nT(
                  "e.g. HIPAA: archive PHI documents after one year",
                )}
                className="rounded border border-border bg-background px-2 py-1 text-sm"
              />
            </label>
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(e) =>
                  setForm((f) => ({ ...f, enabled: e.target.checked }))
                }
              />
              <span>
                {i18nT("Enabled (scheduled task will apply this policy)")}
              </span>
            </label>
          </div>
          <div className="mt-3 flex justify-end gap-2">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setShowCreate(false);
                setForm(INITIAL_FORM);
                setError(null);
              }}
            >
              {i18nT("Cancel")}
            </Button>
            <Button size="sm" onClick={createPolicy}>
              {i18nT("Create")}
            </Button>
          </div>
        </div>
      )}

      <div className="flex-1 overflow-auto">
        {backlogKinds.length > 0 && (
          <div className="m-3 rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-200">
            {i18nRich(
              "{value0} hit the per-run archive cap. Run them again or let the schedule continue draining the backlog.",
              { value0: pluralize(backlogKinds.length, i18nT("policy"), i18nT("policies")) },
            )}
          </div>
        )}
        {policies.length === 0 && !loading && (
          <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
            <IconDatabaseOff className="h-8 w-8 text-muted-foreground" />
            <div>
              <div className="text-sm font-medium text-foreground">
                {i18nT("No archive policies configured")}
              </div>
              <div className="mt-1 max-w-md text-sm text-muted-foreground">
                {i18nT(
                  "Add a policy to archive old records by asset type before they reach the destructive cleanup stage.",
                )}
              </div>
            </div>
            <Button size="sm" onClick={() => setShowCreate(true)}>
              <IconPlus className="mr-1 h-3.5 w-3.5" />
              {i18nT("Add policy")}
            </Button>
          </div>
        )}
        {policies.length > 0 && (
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
              <tr>
                <th className="px-3 py-2 text-left">{i18nT("Policy")}</th>
                <th className="px-3 py-2 text-left">{i18nT("Rule")}</th>
                <th className="px-3 py-2 text-left">{i18nT("Last applied")}</th>
                <th className="px-3 py-2 text-right">{i18nT("Last batch")}</th>
                <th className="px-3 py-2 text-left">{i18nT("Status")}</th>
                <th className="px-3 py-2 text-right">{i18nT("Actions")}</th>
              </tr>
            </thead>
            <tbody>
              {policies.map((p) => {
                const status = statusTone(p);
                return (
                  <tr key={p.id} className="border-t border-border align-top">
                    <td className="px-3 py-2 font-medium">
                      <div>{assetKindLabel(p.asset_kind)}</div>
                      {p.description && (
                        <div className="mt-1 max-w-md text-xs font-normal text-muted-foreground">
                          {p.description}
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2 text-xs">
                      {i18nT("Archive if untouched for {value0}", {
                        value0: " ",
                      })}
                      <span className="font-medium text-foreground">
                        {formatDays(p.archive_after_days)}
                      </span>
                    </td>
                    <td className="px-3 py-2 text-xs">
                      {formatTimestamp(p.last_applied_at)}
                    </td>
                    <td className="px-3 py-2 text-right text-xs">
                      {p.last_archived_count}
                    </td>
                    <td className="px-3 py-2">
                      <button
                        onClick={() => toggleEnabled(p)}
                        className={`rounded border px-2 py-0.5 text-xs ${status.className}`}
                      >
                        {i18nT(status.label)}
                      </button>
                    </td>
                    <td className="px-3 py-2">
                      <div className="flex justify-end gap-1">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => applyPolicy(p)}
                        >
                          {i18nT("Apply now")}
                        </Button>
                        <ActionTooltip label={defineSourceText("Delete policy")}>
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-label={i18nT("Delete policy")}
                            onClick={() => deletePolicy(p)}
                          >
                            <IconTrash size={14} />
                          </Button>
                        </ActionTooltip>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function ActionTooltip({
  label,
  children,
}: {
  label: LocalizedText;
  children: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {i18nT(label)}
      </TooltipContent>
    </Tooltip>
  );
}

function SummaryTile({
  label,
  value,
}: {
  label: LocalizedText;
  value: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-medium text-muted-foreground">
        {i18nT(label)}
      </div>
      <div className="mt-0.5 truncate text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
    </div>
  );
}
