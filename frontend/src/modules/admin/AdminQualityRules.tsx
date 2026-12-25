import {
  IconCheck,
  IconCircleDashed,
  IconLoader2,
  IconPlayerPlay,
  IconPlus,
  IconRefresh,
  IconShieldCheck,
  IconTrash,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import type { ConnectorSchema, SchemaFormValue } from "@/api/types";
import {
  AssetPickerInput,
  type AssetPickerValue,
} from "@/components/shared/AssetPickerInput";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { assetKindLabel } from "@/modules/admin/adminAssetKinds";
import { AdminPageHeader, CopyableCode } from "@/modules/admin/adminUxControls";
import { SchemaForm } from "@/modules/admin/connectors/SchemaForm";
import type { AssetKind } from "@/modules/workspace/api";
import {
  ColumnStatsPreview,
  LabeledInput,
  RuleConfigSummary,
  RuleScheduleSummary,
} from "./AdminQualityRuleDetails";
import {
  IconAction,
  LatestResult,
  SummaryTile,
} from "./AdminQualityRuleStatus";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

export interface QualityRule {
  id: string;
  asset_kind: string;
  asset_id: string;
  name: string;
  rule_type: string;
  config: Record<string, unknown> | null;
  description: string | null;
  enabled: boolean;
  required: boolean;
  /** Per-rule cron override. Null means "follow the global scheduled
   *  quality task cadence" (set in admin config). */
  schedule_cron: string | null;
  last_scheduled_run_at: string | null;
  next_scheduled_run_at: string | null;
  next_retry_at: string | null;
  retry_count: number;
  asset_name: string | null;
  latest_outcome: "pass" | "fail" | "error" | null;
  latest_message: string | null;
  latest_ran_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface RuleTypeDefinition {
  rule_type: string;
  display_name: string;
  description: string;
  supported: boolean;
  config_schema: ConnectorSchema;
}

interface ListResponse {
  rules: QualityRule[];
  rule_types: string[];
}

interface TypeDefinitionsResponse {
  rule_types: RuleTypeDefinition[];
}

interface FormState {
  asset: AssetPickerValue | null;
  name: string;
  rule_type: string;
  config: SchemaFormValue;
  description: string;
  enabled: boolean;
  required: boolean;
  /** Cron string, empty when the user hasn't picked a per-rule
   *  cadence and just wants the global scheduled-tasks cadence. */
  schedule_cron: string;
}

type OutcomeFilter = "all" | "fail" | "error" | "not_run" | "pass";

const EMPTY_FORM: FormState = {
  asset: null,
  name: "",
  rule_type: "not_null",
  config: {},
  description: "",
  enabled: true,
  required: false,
  schedule_cron: "",
};

const DATATABLE_RULE_TYPES = new Set([
  "row_count_delta",
  "unique",
  "range",
  "regex",
  "referential_integrity",
  "custom_sql",
]);

function buildQualityRuleAssetSearchPath(opts: {
  query: string;
  size?: number;
  kindFilter?: AssetKind;
  projectIdFilter?: string;
}): string {
  const params = new URLSearchParams();
  params.set("q", opts.query.trim());
  params.set("size", String(opts.size ?? 25));
  if (opts.kindFilter) params.append("kind", opts.kindFilter);
  if (opts.projectIdFilter) params.append("project_id", opts.projectIdFilter);
  return `/admin/quality-rules/asset-options?${params.toString()}`;
}

function requiredAssetKind(ruleType: string): AssetKind | undefined {
  return DATATABLE_RULE_TYPES.has(ruleType) ? "datatable" : undefined;
}

function isEmptyConfigValue(value: unknown): boolean {
  return value === undefined || value === null || value === "";
}

function validateRuleConfig(
  definition: RuleTypeDefinition,
  config: SchemaFormValue,
): string | null {
  for (const field of definition.config_schema.required ?? []) {
    if (isEmptyConfigValue(config[field])) {
      const label =
        definition.config_schema.properties?.[field]?.title ??
        field.replace(/_/g, " ");
      return `${label} is required`;
    }
  }
  if (
    definition.rule_type === "row_count_delta" &&
    isEmptyConfigValue(config.min) &&
    isEmptyConfigValue(config.max)
  ) {
    return "Set at least one row count bound";
  }
  if (
    definition.rule_type === "range" &&
    isEmptyConfigValue(config.min) &&
    isEmptyConfigValue(config.max)
  ) {
    return "Set at least one range bound";
  }
  return null;
}

export function AdminQualityRules() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [rules, setRules] = useState<QualityRule[]>([]);
  const [ruleTypes, setRuleTypes] = useState<RuleTypeDefinition[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [query, setQuery] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>("all");
  const [requiredOnly, setRequiredOnly] = useState(false);
  const [enabledOnly, setEnabledOnly] = useState(false);
  const [runningRuleId, setRunningRuleId] = useState<string | null>(null);

  const selectedRuleType = useMemo(
    () => ruleTypes.find((type) => type.rule_type === form.rule_type) ?? null,
    [form.rule_type, ruleTypes],
  );
  const assetKindFilter = requiredAssetKind(form.rule_type);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [rulesData, typeData] = await Promise.all([
        apiFetch<ListResponse>("/admin/quality-rules"),
        apiFetch<TypeDefinitionsResponse>("/admin/quality-rules/types"),
      ]);
      setRules(rulesData.rules);
      setRuleTypes(typeData.rule_types);
      setForm((prev) => {
        if (
          typeData.rule_types.some((type) => type.rule_type === prev.rule_type)
        ) {
          return prev;
        }
        const firstSupported = typeData.rule_types.find(
          (type) => type.supported,
        );
        return firstSupported
          ? { ...prev, rule_type: firstSupported.rule_type, config: {} }
          : prev;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const submit = useCallback(async () => {
    if (!form.name.trim()) {
      toast.error(i18nT("Name is required"));
      return;
    }
    if (!form.asset) {
      toast.error(i18nT("Pick an asset"));
      return;
    }
    if (!selectedRuleType) {
      toast.error(i18nT("Pick a rule type"));
      return;
    }
    if (!selectedRuleType.supported) {
      toast.error(i18nT("This rule type is not executable yet"));
      return;
    }
    const configError = validateRuleConfig(selectedRuleType, form.config);
    if (configError) {
      toast.error(configError);
      return;
    }
    setCreating(true);
    try {
      await apiFetch<QualityRule>("/admin/quality-rules", {
        method: "POST",
        body: JSON.stringify({
          asset_kind: form.asset.kind,
          asset_id: form.asset.id,
          name: form.name.trim(),
          rule_type: form.rule_type,
          config: Object.keys(form.config).length > 0 ? form.config : null,
          description: form.description.trim() || null,
          enabled: form.enabled,
          required: form.required,
          schedule_cron: form.schedule_cron.trim() || null,
        }),
      });
      toast.success(
        i18nT('Created rule "{value0}"', { value0: form.name.trim() }),
      );
      setForm(EMPTY_FORM);
      setCreateOpen(false);
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Create failed"));
    } finally {
      setCreating(false);
    }
  }, [
    form.asset,
    form.config,
    form.description,
    form.enabled,
    form.name,
    form.required,
    form.rule_type,
    form.schedule_cron,
    i18nT,
    load,
    selectedRuleType,
  ]);

  const toggleEnabled = useCallback(
    async (rule: QualityRule) => {
      try {
        await apiFetch(`/admin/quality-rules/${rule.id}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: !rule.enabled }),
        });
        await load();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Update failed"),
        );
      }
    },
    [i18nT, load],
  );

  const toggleRequired = useCallback(
    async (rule: QualityRule) => {
      try {
        await apiFetch(`/admin/quality-rules/${rule.id}`, {
          method: "PATCH",
          body: JSON.stringify({ required: !rule.required }),
        });
        await load();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Update failed"),
        );
      }
    },
    [i18nT, load],
  );

  const remove = useCallback(
    async (rule: QualityRule) => {
      if (
        !(await confirm({
          title: defineText('Delete rule "{value0}"?', { value0: rule.name }),
          description: i18nT(
            "History is preserved — rows in quality_runs stay so past failures remain auditable.",
          ),
        }))
      ) {
        return;
      }
      try {
        await apiFetch(`/admin/quality-rules/${rule.id}`, { method: "DELETE" });
        toast.success(i18nT('Deleted "{value0}"', { value0: rule.name }));
        await load();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Delete failed"),
        );
      }
    },
    [confirm, i18nT, load],
  );

  const runNow = useCallback(
    async (rule: QualityRule) => {
      setRunningRuleId(rule.id);
      try {
        await apiFetch<QualityRule>(`/admin/quality-rules/${rule.id}/run`, {
          method: "POST",
        });
        toast.success(i18nT('Ran "{value0}"', { value0: rule.name }));
        await load();
      } catch (err) {
        toast.error(err instanceof Error ? err.message : i18nT("Run failed"));
      } finally {
        setRunningRuleId(null);
      }
    },
    [i18nT, load],
  );

  const summary = useMemo(() => {
    const protectedAssets = new Set(
      rules.filter((rule) => rule.enabled).map((rule) => rule.asset_id),
    ).size;
    return {
      protectedAssets,
      failingRequired: rules.filter(
        (rule) => rule.required && rule.latest_outcome === "fail",
      ).length,
      errors: rules.filter((rule) => rule.latest_outcome === "error").length,
      notRun: rules.filter((rule) => !rule.latest_outcome).length,
      passing: rules.filter((rule) => rule.latest_outcome === "pass").length,
    };
  }, [rules]);

  const filteredRules = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return rules.filter((rule) => {
      const outcome = rule.latest_outcome ?? "not_run";
      if (outcomeFilter !== "all" && outcome !== outcomeFilter) return false;
      if (requiredOnly && !rule.required) return false;
      if (enabledOnly && !rule.enabled) return false;
      if (!needle) return true;
      const haystack = [
        rule.name,
        rule.description,
        rule.asset_name,
        rule.asset_kind,
        rule.rule_type,
        rule.latest_message,
        rule.asset_id,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(needle);
    });
  }, [enabledOnly, outcomeFilter, query, requiredOnly, rules]);

  const canSubmit =
    !creating &&
    !!form.asset &&
    !!form.name.trim() &&
    selectedRuleType?.supported === true;

  return (
    <div className="flex h-full flex-col">
      <div className="px-3 pb-2 pt-2">
        <AdminPageHeader
          icon={<IconShieldCheck />}
          title={i18nT("Quality Rules")}
          actions={
            <>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setCreateOpen((open) => !open)}
              >
                <IconPlus className="mr-1 h-3.5 w-3.5" />
                {i18nRich("New rule")}
              </Button>
              <Button
                variant="outline"
                size="icon"
                onClick={load}
                disabled={loading}
                aria-label={i18nT("Refresh quality rules")}
                title={i18nT("Refresh")}
              >
                <IconRefresh
                  size={14}
                  className={loading ? "animate-spin" : ""}
                />
              </Button>
            </>
          }
        />
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        <section className="grid grid-cols-2 gap-2 lg:grid-cols-5">
          <SummaryTile
            label={defineSourceText("Protected assets")}
            value={summary.protectedAssets.toLocaleString(getActiveLocale())}
            tone="neutral"
          />
          <SummaryTile
            label={defineSourceText("Failing required")}
            value={summary.failingRequired.toLocaleString(getActiveLocale())}
            tone={summary.failingRequired > 0 ? "bad" : "good"}
          />
          <SummaryTile
            label={defineSourceText("Errors")}
            value={summary.errors.toLocaleString(getActiveLocale())}
            tone={summary.errors > 0 ? "warn" : "neutral"}
          />
          <SummaryTile
            label={defineSourceText("Not run")}
            value={summary.notRun.toLocaleString(getActiveLocale())}
            tone={summary.notRun > 0 ? "warn" : "neutral"}
          />
          <SummaryTile
            label={defineSourceText("Passing")}
            value={summary.passing.toLocaleString(getActiveLocale())}
            tone="good"
          />
        </section>

        <section className="flex flex-wrap items-center gap-2 rounded border border-border bg-muted/20 p-2">
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={i18nT("Search rules, assets, messages...")}
            className="min-w-[16rem] flex-1 rounded border border-border bg-background px-2 py-1 text-xs"
          />
          <select
            value={outcomeFilter}
            onChange={(event) =>
              setOutcomeFilter(event.target.value as OutcomeFilter)
            }
            className="rounded border border-border bg-background px-2 py-1 text-xs"
            aria-label={i18nT("Filter by latest result")}
          >
            <option value="all">{i18nT("All results")}</option>
            <option value="fail">{i18nT("Failing")}</option>
            <option value="error">{i18nT("Errors")}</option>
            <option value="not_run">{i18nT("Not run")}</option>
            <option value="pass">{i18nT("Passing")}</option>
          </select>
          <label className="flex items-center gap-1.5 text-xs">
            <input
              type="checkbox"
              checked={requiredOnly}
              onChange={(event) => setRequiredOnly(event.target.checked)}
            />
            {i18nT("Required only")}
          </label>
          <label className="flex items-center gap-1.5 text-xs">
            <input
              type="checkbox"
              checked={enabledOnly}
              onChange={(event) => setEnabledOnly(event.target.checked)}
            />
            {i18nT("Enabled only")}
          </label>
        </section>

        {createOpen && (
          <section
            className="rounded border border-border bg-muted/20 p-3"
            data-testid="quality-rule-form"
          >
            <h2 className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide">
              <IconPlus className="h-3.5 w-3.5" />
              {i18nT("New rule")}
            </h2>
            <div className="mb-2">
              <label className="text-caption uppercase tracking-wide text-muted-foreground">
                {i18nT("Asset")}
              </label>
              <div className="mt-0.5">
                <AssetPickerInput
                  value={form.asset}
                  onChange={(asset) => setForm({ ...form, asset })}
                  kindFilter={assetKindFilter}
                  searchPathBuilder={buildQualityRuleAssetSearchPath}
                  testId="qr-asset"
                />
              </div>
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <LabeledInput
                label={defineSourceText("Name")}
                value={form.name}
                onChange={(v) => setForm({ ...form, name: v })}
                placeholder={i18nT("eg. revenue-freshness")}
                testId="qr-name"
              />
              <label>
                <div className="text-caption uppercase tracking-wide text-muted-foreground">
                  {i18nT("Rule type")}
                </div>
                <select
                  value={form.rule_type}
                  onChange={(e) => {
                    const nextRuleType = e.target.value;
                    const nextAssetKind = requiredAssetKind(nextRuleType);
                    setForm({
                      ...form,
                      rule_type: nextRuleType,
                      asset:
                        nextAssetKind && form.asset?.kind !== nextAssetKind
                          ? null
                          : form.asset,
                      config: {},
                    });
                  }}
                  className="mt-0.5 w-full rounded border border-border bg-background px-2 py-1 text-xs"
                  data-testid="qr-type"
                >
                  {ruleTypes.map((type) => (
                    <option
                      key={type.rule_type}
                      value={type.rule_type}
                      disabled={!type.supported}
                    >
                      {type.display_name}
                      {type.supported ? "" : i18nT("(not executable)")}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {selectedRuleType ? (
              <p className="mt-2 rounded border border-border bg-background px-2 py-1.5 text-xs text-muted-foreground">
                {selectedRuleType.description}
              </p>
            ) : null}
            <LabeledInput
              className="mt-2"
              label={defineSourceText("Description")}
              value={form.description}
              onChange={(v) => setForm({ ...form, description: v })}
              testId="qr-description"
            />
            <LabeledInput
              className="mt-2"
              label={defineSourceText("Schedule (cron)")}
              value={form.schedule_cron}
              onChange={(v) => setForm({ ...form, schedule_cron: v })}
              placeholder={i18nT(
                "Leave empty to follow the global cadence (e.g. 0 */6 * * *)",
              )}
              testId="qr-schedule-cron"
            />
            {selectedRuleType?.config_schema &&
            Object.keys(selectedRuleType.config_schema.properties ?? {})
              .length > 0 ? (
              <div className="mt-3">
                <div className="mb-1 text-caption uppercase tracking-wide text-muted-foreground">
                  {i18nT("Configuration")}
                </div>
                <SchemaForm
                  schema={selectedRuleType.config_schema}
                  value={form.config}
                  onChange={(config) => setForm({ ...form, config })}
                  idPrefix="quality-rule-config"
                />
                {form.asset?.kind === "datatable" &&
                  typeof form.config.column === "string" &&
                  form.config.column && (
                    <ColumnStatsPreview
                      tableId={form.asset.id}
                      columnName={form.config.column}
                    />
                  )}
              </div>
            ) : (
              <p className="mt-3 rounded border border-dashed border-border px-3 py-2 text-xs text-muted-foreground">
                {i18nT(
                  "This rule type does not need additional configuration.",
                )}
              </p>
            )}
            <div className="mt-3 flex items-center justify-between">
              <label className="flex items-center gap-1.5 text-xs">
                <input
                  type="checkbox"
                  checked={form.enabled}
                  onChange={(e) =>
                    setForm({ ...form, enabled: e.target.checked })
                  }
                  data-testid="qr-enabled"
                />
                {i18nRich("Enabled")}
              </label>
              <label className="flex items-center gap-1.5 text-xs">
                <input
                  type="checkbox"
                  checked={form.required}
                  onChange={(e) =>
                    setForm({ ...form, required: e.target.checked })
                  }
                  data-testid="qr-required"
                />
                {i18nRich("Required")}
              </label>
              <Button
                size="sm"
                onClick={submit}
                disabled={!canSubmit}
                data-testid="qr-submit"
              >
                {creating ? (
                  <IconLoader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
                ) : (
                  <IconPlus className="mr-1 h-3.5 w-3.5" />
                )}{" "}
                {i18nRich("Create")}
              </Button>
            </div>
          </section>
        )}

        <section>
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            {i18nT(
              "{total, plural, one {{visible} of # rule} other {{visible} of # rules}}",
              { visible: filteredRules.length, total: rules.length },
            )}
          </h2>
          {filteredRules.length === 0 ? (
            <div className="rounded border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
              {loading ? (
                <span className="inline-flex items-center gap-2">
                  <IconLoader2 className="h-4 w-4 animate-spin" />{" "}
                  {i18nRich("Loading…")}
                </span>
              ) : rules.length === 0 ? (
                i18nT(
                  "No rules yet. Create one when an asset needs a quality expectation.",
                )
              ) : (
                i18nT("No rules match the current filters.")
              )}
            </div>
          ) : (
            <div className="overflow-hidden rounded border border-border">
              <table
                className="w-full text-xs"
                data-testid="quality-rules-table"
              >
                <thead className="bg-muted/30">
                  <tr>
                    <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                      {i18nT("Rule")}
                    </th>
                    <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                      {i18nT("Asset")}
                    </th>
                    <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                      {i18nT("Latest result")}
                    </th>
                    <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                      {i18nT("Config")}
                    </th>
                    <th className="px-3 py-2 text-left font-semibold text-muted-foreground">
                      {i18nT("Schedule")}
                    </th>
                    <th className="w-28 px-3 py-2 text-right font-semibold text-muted-foreground">
                      {i18nT("Actions")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {filteredRules.map((rule) => {
                    const type = ruleTypes.find(
                      (entry) => entry.rule_type === rule.rule_type,
                    );
                    return (
                      <tr
                        key={rule.id}
                        className="border-t border-border hover:bg-surface-hover"
                        data-testid={`qr-row-${rule.id}`}
                      >
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-2">
                            <div className="font-medium text-foreground">
                              {rule.name}
                            </div>
                            {rule.required && (
                              <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-caption font-medium text-amber-700 dark:border-amber-500/50 dark:bg-amber-500/10 dark:text-amber-300">
                                {i18nT("Required")}
                              </span>
                            )}
                            {!rule.enabled && (
                              <span className="rounded border border-border bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
                                {i18nT("Paused")}
                              </span>
                            )}
                          </div>
                          <div className="text-caption text-muted-foreground">
                            {type?.display_name ?? rule.rule_type}
                          </div>
                          {rule.description && (
                            <div className="text-caption text-muted-foreground">
                              {rule.description}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-2">
                          <div className="text-caption font-medium text-foreground">
                            {rule.asset_name ?? assetKindLabel(rule.asset_kind)}
                          </div>
                          <div className="text-caption text-muted-foreground">
                            {assetKindLabel(rule.asset_kind)}
                          </div>
                          <details className="mt-0.5">
                            <summary className="cursor-pointer text-caption text-muted-foreground hover:text-foreground">
                              {i18nT("Technical id")}
                            </summary>
                            <div className="mt-1">
                              <CopyableCode value={rule.asset_id} />
                            </div>
                          </details>
                        </td>
                        <td className="px-3 py-2">
                          <LatestResult rule={rule} />
                        </td>
                        <td className="max-w-[18rem] px-3 py-2">
                          <RuleConfigSummary rule={rule} definition={type} />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <RuleScheduleSummary rule={rule} />
                        </td>
                        <td className="px-3 py-2">
                          <div className="flex justify-end gap-1">
                            <IconAction
                              label={defineSourceText("Run now")}
                              onClick={() => runNow(rule)}
                              disabled={runningRuleId === rule.id}
                            >
                              {runningRuleId === rule.id ? (
                                <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <IconPlayerPlay className="h-3.5 w-3.5" />
                              )}
                            </IconAction>
                            <IconAction
                              label={
                                rule.enabled ? defineSourceText("Pause rule") : defineSourceText("Enable rule")
                              }
                              onClick={() => toggleEnabled(rule)}
                              testId={`qr-toggle-${rule.id}`}
                            >
                              {rule.enabled ? (
                                <IconCircleDashed className="h-3.5 w-3.5" />
                              ) : (
                                <IconCheck className="h-3.5 w-3.5" />
                              )}
                            </IconAction>
                            <IconAction
                              label={
                                rule.required
                                  ? defineSourceText("Remove required gate")
                                  : defineSourceText("Make required gate")
                              }
                              onClick={() => toggleRequired(rule)}
                              testId={`qr-required-toggle-${rule.id}`}
                            >
                              <IconShieldCheck className="h-3.5 w-3.5" />
                            </IconAction>
                            <IconAction
                              label={defineSourceText("Delete rule")}
                              onClick={() => remove(rule)}
                              danger
                              testId={`qr-delete-${rule.id}`}
                            >
                              <IconTrash className="h-3.5 w-3.5" />
                            </IconAction>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
