import type { LocalizedText } from "@/lib/i18n";
import { useCallback, useEffect, useMemo, useState } from "react";
import { IconLoader2, IconRefresh, IconShieldCheck } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { OperationsValidationPanel } from "@/modules/operations/OperationsValidationPanel";
import { selectedFromNodeId } from "@/modules/operations/operationsWorkspaceHelpers";
import {
  fetchValidationReport,
  type OntologyValidationIssue,
  type OntologyValidationReport,
  type StudioSectionProps,
} from "./api";
import {
  DataTable,
  EmptyState,
  ErrorNote,
  SkeletonRows,
  StatusChip,
  type Column,
  type StatusTone,
} from "./ui";
import { useOperationalModel } from "./useOperationalModel";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";

// The structural audit of the whole ontology: parent-DAG cycles and broken
// parents, relationship endpoints that no longer resolve, and operation types
// whose state machines drifted from their target entity type. Errors mean the
// write validators would reject the definition today; warnings mean it still
// functions but references a deprecated neighbor.

const KIND_LABELS: Record<string, LocalizedText> = {
  entity_type: defineText("Kinds"),
  relationship_type: defineText("Link kinds"),
  operation_type: defineText("Work kinds"),
};

function severityTone(
  severity: OntologyValidationIssue["severity"],
): StatusTone {
  return severity === "error" ? "danger" : "warning";
}

export function ValidationSection({
  projectId,
  workspaceId,
  refreshToken,
  onNavigate,
}: StudioSectionProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { workbench } = useOperationalModel(
    workspaceId,
    projectId,
    refreshToken,
  );
  const modelIssues = workbench.issues;
  const [report, setReport] = useState<OntologyValidationReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [localRefresh, setLocalRefresh] = useState(0);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        setReport(await fetchValidationReport(workspaceId, signal));
      } catch (err) {
        if ((err as { name?: string } | null)?.name === "AbortError") return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Unable to check for problems"),
        );
      } finally {
        setLoading(false);
      }
    },
    [workspaceId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load, refreshToken, localRefresh]);

  const grouped = useMemo(() => {
    const groups = new Map<string, OntologyValidationIssue[]>();
    for (const issue of report?.issues ?? []) {
      const list = groups.get(issue.kind) ?? [];
      list.push(issue);
      groups.set(issue.kind, list);
    }
    return groups;
  }, [report]);

  const openSubject = useCallback(
    (issue: OntologyValidationIssue) => {
      if (issue.kind === "entity_type") {
        onNavigate("schema", { entityType: issue.subject });
      } else if (issue.kind === "relationship_type") {
        onNavigate("schema", { tab: "relationships" });
      }
    },
    [onNavigate],
  );

  const errors = report?.counts?.errors ?? 0;
  const warnings = report?.counts?.warnings ?? 0;

  const columns: Array<Column<OntologyValidationIssue>> = [
    {
      key: "severity",
      header: defineSourceText("Severity"),
      className: "w-24",
      render: (issue) => (
        <StatusChip tone={severityTone(issue.severity)}>
          {issue.severity}
        </StatusChip>
      ),
    },
    {
      key: "subject",
      header: defineSourceText("Subject"),
      className: "font-medium",
      render: (issue) => issue.subject,
    },
    {
      key: "detail",
      header: defineSourceText("Detail"),
      className: "text-muted-foreground",
      render: (issue) => issue.detail,
    },
  ];

  const navigableKinds = new Set(["entity_type", "relationship_type"]);

  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2.5">
          {report ? (
            <StatusChip
              tone={report.ok ? (warnings ? "warning" : "success") : "danger"}
            >
              {report.ok
                ? warnings
                  ? i18nT(
                      "{count, plural, one {# warning} other {# warnings}}",
                      { count: warnings },
                    )
                  : i18nT("No problems")
                : i18nT("{count, plural, one {# problem} other {# problems}}", {
                    count: errors,
                  })}
            </StatusChip>
          ) : (
            <StatusChip tone="neutral" spinning={loading}>
              {loading ? i18nT("Checking") : i18nT("Problems")}
            </StatusChip>
          )}
          <div>
            <h3 className="text-sm font-semibold">
              {report
                ? report.ok
                  ? i18nT("No problems found")
                  : i18nT(
                      "{errors, plural, one {# problem} other {# problems}}{warningSummary}",
                      {
                        errors,
                        warningSummary: warnings
                          ? i18nT(
                              ", {count, plural, one {# warning} other {# warnings}}",
                              { count: warnings },
                            )
                          : "",
                      },
                    )
                : loading
                  ? i18nT("Checking the Data Map…")
                  : i18nT("Problems")}
            </h3>
            {report ? (
              <p className="text-xs text-muted-foreground">
                {report.ok
                  ? i18nT(
                      "Kinds checked: {value0} · Link kinds: {value1} · Work kinds: {value2}",
                      {
                        value0: report.counts.entity_types,
                        value1: report.counts.relationship_types,
                        value2: report.counts.operation_types,
                      },
                    )
                  : i18nT(
                      "Fix these problems in Blueprint or ask the agent to fix them.",
                    )}
              </p>
            ) : null}
          </div>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="h-7 shrink-0"
          onClick={() => setLocalRefresh((token) => token + 1)}
          disabled={loading}
        >
          {loading ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconRefresh className="h-3.5 w-3.5" />
          )}{" "}
          {i18nRich("Re-check")}
        </Button>
      </div>

      {error ? <ErrorNote message={error} /> : null}

      {!report && loading ? <SkeletonRows count={4} /> : null}

      {report && report.issues.length ? (
        <div className="mt-4 space-y-5">
          {[...grouped.entries()].map(([kind, issues]) => (
            <section key={kind} aria-label={i18nT(KIND_LABELS[kind] ?? kind)}>
              <h4 className="mb-1.5 text-label font-medium text-muted-foreground">
                {i18nT(KIND_LABELS[kind] ?? kind)}{" "}
                <span className="tabular-nums text-muted-foreground/70">
                  ({issues.length})
                </span>
              </h4>
              <div className="overflow-hidden rounded-md border border-border">
                <DataTable
                  columns={columns}
                  rows={issues}
                  rowKey={(issue) =>
                    `${issue.code}-${issue.subject}-${issue.detail}`
                  }
                  onRowClick={
                    navigableKinds.has(kind) ? openSubject : undefined
                  }
                  empty={null}
                />
              </div>
            </section>
          ))}
        </div>
      ) : null}

      {report && !report.issues.length && !modelIssues.length ? (
        <div className="mt-4">
          <EmptyState
            icon={IconShieldCheck}
            title={i18nT("Nothing to fix")}
            hint={defineSourceText(
              "Problems appear here when a change or import breaks a kind, link, or workflow.",
            )}
          />
        </div>
      ) : null}

      {/* The operational model's own coherence check: an action whose target
          object no longer declares its source or resulting state, an object
          with a state machine nothing can move it through. Validation used to
          appear in two workspaces reporting two different things and calling
          both "Validation"; this is the other half, on the same page. */}
      {modelIssues.length ? (
        <section className="mt-6">
          <h3 className="mb-2 text-label font-medium text-muted-foreground">
            {i18nT("Objects and actions")}
          </h3>
          <OperationsValidationPanel
            issues={modelIssues}
            onOpenIssue={(nodeId) => {
              const selected = selectedFromNodeId(nodeId);
              if (!selected) return;
              if (selected.kind === "action") {
                onNavigate("actions", { actionType: selected.name });
              } else {
                onNavigate("schema", {
                  tab: "entity-types",
                  entityType: selected.name,
                });
              }
            }}
          />
        </section>
      ) : null}
    </div>
  );
}
