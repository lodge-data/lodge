import { useCallback, useEffect, useMemo, useState } from "react";
import {
  IconAlertTriangle,
  IconCheck,
  IconDeviceFloppy,
  IconLoader2,
  IconRefresh,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { formatNumber, useI18n } from "@/lib/i18n";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  fetchNameGroupReport,
  appendNameGroupReport,
  ruleSavings,
  saveNameRules,
  type NameGroup,
  type NameGroupReport,
  type NameRuleDecision,
} from "./nameRulesApi";
import { compactCount } from "./uiHelpers";

const REPORT_PAGE_SIZE = 100;

function decisionFor(
  group: NameGroup,
  staged: Map<string, NameRuleDecision | null>,
): NameRuleDecision | null {
  const pending = staged.get(group.normalized_name);
  return pending === undefined ? group.rule_decision : pending;
}

export function ResolutionNameRulesPanel({
  projectId,
  entityTypeName,
  refreshToken,
  onSaved,
}: {
  projectId: string;
  entityTypeName: string;
  refreshToken: number;
  onSaved: () => void;
}) {
  const { locale } = useI18n();
  const [report, setReport] = useState<NameGroupReport | null>(null);
  const [staged, setStaged] = useState<Map<string, NameRuleDecision | null>>(
    new Map(),
  );
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async ({
      append = false,
      offset = 0,
      signal,
    }: {
      append?: boolean;
      offset?: number;
      signal?: AbortSignal;
    } = {}) => {
      if (!entityTypeName) return;
      if (append) setLoadingMore(true);
      else setLoading(true);
      setError(null);
      try {
        const next = await fetchNameGroupReport(
          projectId,
          entityTypeName,
          REPORT_PAGE_SIZE,
          offset,
          signal,
        );
        setReport((current) =>
          appendNameGroupReport(append ? current : null, next),
        );
        if (!append) setStaged(new Map());
      } catch (cause) {
        if (!signal?.aborted) {
          setError(cause instanceof Error ? cause.message : String(cause));
        }
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [entityTypeName, projectId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load({ signal: controller.signal });
    return () => controller.abort();
  }, [load, refreshToken]);

  const savings = useMemo(() => ruleSavings(report, staged), [report, staged]);

  function stage(group: NameGroup, decision: NameRuleDecision) {
    setStaged((current) => {
      const next = new Map(current);
      next.set(
        group.normalized_name,
        decisionFor(group, current) === decision ? null : decision,
      );
      return next;
    });
  }

  async function save() {
    if (!report || staged.size === 0) return;
    const byName = new Map(
      report.groups.map((group) => [group.normalized_name, group]),
    );
    const changes = [...staged.entries()].flatMap(([normalized, decision]) => {
      const group = byName.get(normalized);
      return group ? [{ name: group.display_name, decision }] : [];
    });
    setSaving(true);
    try {
      const result = await saveNameRules({
        projectId,
        entityTypeName,
        changes,
      });
      toast.success(
        `Saved ${changes.length} name decision${changes.length === 1 ? "" : "s"} as contract v${result.contract_version}`,
      );
      onSaved();
      await load();
    } catch (cause) {
      toast.error(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b border-border px-3">
        <span className="text-xs font-medium">Name-set decisions</span>
        {report ? (
          <span className="text-[11px] tabular-nums text-muted-foreground">
            {compactCount(report.duplicate_groups)} duplicate names ·{" "}
            {compactCount(report.total_pairwise)} comparisons
          </span>
        ) : null}
        {savings.avoided > 0 ? (
          <span className="text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
            {(savings.share * 100).toFixed(1)}% settled by rule
          </span>
        ) : null}
        <Button
          size="icon"
          variant="ghost"
          className="ml-auto h-7 w-7"
          aria-label="Refresh name groups"
          onClick={() => void load()}
          disabled={loading}
        >
          {loading ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconRefresh className="h-3.5 w-3.5" />
          )}
        </Button>
        <Button
          size="sm"
          className="h-7"
          onClick={() => void save()}
          disabled={saving || staged.size === 0}
        >
          {saving ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconDeviceFloppy className="h-3.5 w-3.5" />
          )}
          Save {staged.size || ""}
        </Button>
      </div>

      <div className="min-h-0 overflow-auto">
        {error ? (
          <div className="m-3 border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {error}
          </div>
        ) : null}
        {!loading && report?.groups.length === 0 ? (
          <div className="p-6 text-center text-xs text-muted-foreground">
            No duplicate-name groups found for {entityTypeName}.
          </div>
        ) : null}
        {loading && !report ? (
          <div className="space-y-1 p-3">
            {Array.from({ length: 6 }, (_, index) => (
              <div key={index} className="h-9 animate-pulse bg-muted" />
            ))}
          </div>
        ) : null}
        {report?.groups.length ? (
          <>
            <table className="w-full table-fixed text-left text-xs">
              <thead className="sticky top-0 z-10 border-b border-border bg-background text-[11px] text-muted-foreground">
                <tr>
                  <th className="px-3 py-1.5 font-medium">Name</th>
                  <th className="w-14 px-2 py-1.5 text-right font-medium">
                    Records
                  </th>
                  <th className="w-20 px-2 py-1.5 text-right font-medium">
                    Comparisons
                  </th>
                  <th className="w-20 px-2 py-1.5 font-medium">Decision</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {report.groups.map((group) => {
                  const active = decisionFor(group, staged);
                  return (
                    <tr
                      key={group.normalized_name}
                      className="hover:bg-muted/30"
                    >
                      <td className="min-w-0 px-3 py-1.5">
                        <div className="truncate font-medium">
                          {group.display_name}
                        </div>
                        <div className="truncate text-[10px] text-muted-foreground">
                          {group.sample_contexts[0] || "No record context"}
                        </div>
                      </td>
                      <td className="px-2 py-1.5 text-right tabular-nums">
                        {formatNumber(group.record_count, locale)}
                      </td>
                      <td className="px-2 py-1.5 text-right tabular-nums">
                        {formatNumber(group.pairwise, locale)}
                      </td>
                      <td className="px-2 py-1.5">
                        <div className="flex gap-1">
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                size="icon"
                                variant={
                                  active === "same_entity"
                                    ? "default"
                                    : "outline"
                                }
                                className="h-7 w-7"
                                aria-label={`Treat ${group.display_name} as the same entity`}
                                onClick={() => stage(group, "same_entity")}
                              >
                                <IconCheck className="h-3.5 w-3.5" />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>
                              Automatically treat this name set as one entity
                            </TooltipContent>
                          </Tooltip>
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Button
                                size="icon"
                                variant={
                                  active === "adjudicate"
                                    ? "default"
                                    : "outline"
                                }
                                className="h-7 w-7"
                                aria-label={`Adjudicate ${group.display_name}`}
                                onClick={() => stage(group, "adjudicate")}
                              >
                                <IconAlertTriangle className="h-3.5 w-3.5" />
                              </Button>
                            </TooltipTrigger>
                            <TooltipContent>
                              Send this name set through candidate adjudication
                            </TooltipContent>
                          </Tooltip>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="sticky bottom-0 flex h-9 items-center justify-end gap-3 border-t border-border bg-background px-3 text-[11px] text-muted-foreground">
              <span className="tabular-nums">
                Showing {formatNumber(report.groups.length, locale)} of{" "}
                {formatNumber(report.duplicate_groups, locale)}
              </span>
              {report.groups.length < report.duplicate_groups ? (
                <Button
                  size="sm"
                  variant="outline"
                  className="h-7"
                  disabled={loadingMore}
                  onClick={() =>
                    void load({ append: true, offset: report.groups.length })
                  }
                >
                  {loadingMore ? (
                    <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : null}
                  Load{" "}
                  {formatNumber(
                    Math.min(
                      REPORT_PAGE_SIZE,
                      report.duplicate_groups - report.groups.length,
                    ),
                    locale,
                  )}{" "}
                  more
                </Button>
              ) : null}
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}
