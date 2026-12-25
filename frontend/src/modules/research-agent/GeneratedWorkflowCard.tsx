import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function GeneratedWorkflowCard({
  result,
  onExpand,
}: {
  result: Record<string, unknown>;
  onExpand?: (type: WorkspaceType, data: Record<string, unknown>) => void;
}) {
  const { t: i18nT } = useI18n();
  const pipeline = recordField(result.managed_pipeline);
  const command = recordField(result.command);
  const verification = recordField(result.verification_run);
  const name = stringField(pipeline?.name) ?? "Generated pipeline";
  const status =
    stringField(pipeline?.status) ?? stringField(pipeline?.operator_status);
  const operatorMessage = stringField(pipeline?.operator_message);
  const triggerSummary = recordField(pipeline?.trigger_summary);
  const triggerText =
    stringField(pipeline?.schedule_summary) ??
    triggerCountsLabel(recordField(triggerSummary?.counts_by_type));
  const verificationStatus = stringField(verification?.status);
  const verificationNodes = arrayField(verification?.nodes)
    .map(recordField)
    .filter((node): node is Record<string, unknown> => Boolean(node));
  const nodeCounts = countByStatus(verificationNodes);
  const outputCount = verificationNodes.reduce(
    (total, node) => total + arrayField(node.outputs).length,
    0,
  );
  const canOpen =
    onExpand &&
    command &&
    typeof command.open_workspace === "string" &&
    typeof command.workspace_id === "string";

  return (
    <div className="rounded-lg border border-border/60 bg-background px-3.5 py-3 shadow-sm">
      <div className="flex min-w-0 items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate text-sm font-semibold text-foreground">
            {name}
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-caption text-muted-foreground">
            {status ? <WorkflowPill label={status} /> : null}
            {triggerText ? <span>{triggerText}</span> : null}
          </div>
        </div>
        {canOpen ? (
          <button
            type="button"
            onClick={() => onExpand("workflow_automation", command)}
            className="shrink-0 rounded border border-border bg-background px-2 py-1 text-caption font-medium text-foreground hover:bg-muted"
          >
            {i18nT("Open pipeline")}
          </button>
        ) : null}
      </div>
      {operatorMessage ? (
        <div className="mt-2 text-label leading-relaxed text-muted-foreground">
          {operatorMessage}
        </div>
      ) : null}
      {verification ? (
        <div className="mt-2 rounded-md border border-border/50 bg-muted/20 px-2.5 py-2">
          <div className="flex flex-wrap items-center gap-1.5 text-caption">
            <span className="font-medium text-foreground">
              {i18nT("Verification run")}
            </span>
            {verificationStatus ? (
              <WorkflowPill label={verificationStatus} />
            ) : null}
            {verificationNodes.length > 0 ? (
              <span className="text-muted-foreground">
                {i18nT("{count, plural, one {# step} other {# steps}}", {
                  count: verificationNodes.length,
                })}
              </span>
            ) : null}
            {outputCount > 0 ? (
              <span className="text-muted-foreground">
                {i18nT("{count, plural, one {# output} other {# outputs}}", {
                  count: outputCount,
                })}
              </span>
            ) : null}
          </div>
          {nodeCounts.length > 0 ? (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {nodeCounts.map(([nodeStatus, count]) => (
                <WorkflowPill
                  key={nodeStatus}
                  label={defineSourceText("{value0} {value1}", { value0: count, value1: nodeStatus })}
                />
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function WorkflowPill({ label }: { label: string }) {
  return (
    <span className="inline-flex min-w-0 max-w-full rounded border border-border/60 bg-muted/30 px-1.5 py-0.5 text-caption font-medium text-muted-foreground">
      <span className="truncate">{label.replace(/_/g, " ")}</span>
    </span>
  );
}

function recordField(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function arrayField(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function stringField(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function triggerCountsLabel(
  counts: Record<string, unknown> | null,
): string | null {
  if (!counts) return null;
  const parts = Object.entries(counts)
    .filter(([, value]) => typeof value === "number" && value > 0)
    .map(([key, value]) => `${value} ${key.replace(/_/g, " ")}`);
  return parts.length > 0 ? parts.join(" · ") : null;
}

function countByStatus(
  nodes: Record<string, unknown>[],
): Array<[string, number]> {
  const counts = new Map<string, number>();
  for (const node of nodes) {
    const status = stringField(node.status);
    if (!status) continue;
    counts.set(status, (counts.get(status) ?? 0) + 1);
  }
  return Array.from(counts.entries()).sort(([left], [right]) =>
    left.localeCompare(right),
  );
}
