import {
  IconAlertTriangle,
  IconClock,
  IconLoader2,
  IconLock,
  IconTrash,
} from "@tabler/icons-react";
import { Link } from "react-router-dom";
import type { AssetKind } from "@/modules/workspace/api";
import { formatAssetLabel } from "@/modules/workspace/format";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type {
  AssetTraceResponse,
  LineageEdge,
  TraceEdge,
  TraceNode,
  TraceStatus,
  TraceStatusCode,
} from "./api";
import { TraceEvidenceList, TraceStatusPill } from "./TraceEvidenceRows";
import { useAssetTrace } from "./useAssetTrace";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface TraceInspectorProps {
  projectId: string;
  assetKind: AssetKind;
  assetId: string;
  depth?: number;
  focusEdge?: LineageEdge | null;
  className?: string;
}

export function TraceInspector({
  assetKind,
  assetId,
  depth = 3,
  focusEdge,
  className,
}: TraceInspectorProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const state = useAssetTrace(assetKind, assetId, {
    direction: "both",
    depth,
    maxNodes: 500,
  });

  if (state.status === "loading") {
    return (
      <div
        className={`text-muted-foreground flex items-center gap-2 text-sm ${className ?? ""}`}
        data-testid="trace-inspector"
      >
        <IconLoader2 className="h-4 w-4 animate-spin" />
        {i18nRich("Loading trace…")}
      </div>
    );
  }

  if (state.status === "error") {
    return (
      <div
        className={`text-destructive text-sm ${className ?? ""}`}
        data-testid="trace-inspector"
      >
        {i18nT(state.message)}
      </div>
    );
  }

  return (
    <TraceInspectorBody
      trace={state.trace}
      focusEdge={focusEdge}
      className={className}
    />
  );
}

function TraceInspectorBody({
  trace,
  focusEdge,
  className,
}: {
  trace: AssetTraceResponse;
  focusEdge?: LineageEdge | null;
  className?: string;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const nodeByKey = new Map(
    trace.nodes.map((node) => [`${node.kind}:${node.id}`, node] as const),
  );
  const leading = trace.statuses[0];
  const issueStatuses = trace.statuses.filter(
    (status) =>
      status.code !== "complete_path" && status.code !== "partial_path",
  );
  const evidenceEdges = focusEdge
    ? trace.edges.filter((edge) => traceEdgeMatchesLineageEdge(edge, focusEdge))
    : trace.edges;

  return (
    <div
      className={`space-y-4 text-sm ${className ?? ""}`}
      data-testid="trace-inspector"
    >
      <div className="flex flex-wrap items-center gap-2">
        <TraceStatusPill status={leading} />
        <span className="text-muted-foreground text-xs">
          {i18nRich("{value0} nodes", { value0: trace.nodes.length })}
        </span>
        <span className="text-muted-foreground text-xs">
          {i18nRich("{value0} edges", { value0: trace.edges.length })}
        </span>
        <span className="text-muted-foreground text-xs">
          {i18nRich("{value0} ms", { value0: trace.limits.elapsed_ms })}
        </span>
      </div>

      {focusEdge ? (
        <FocusedProvenanceSummary
          edge={focusEdge}
          count={evidenceEdges.length}
        />
      ) : null}

      {issueStatuses.length > 0 && (
        <div className="space-y-1.5">
          {issueStatuses.slice(0, 5).map((status, index) => (
            <TraceIssue key={`${status.code}-${index}`} status={status} />
          ))}
        </div>
      )}

      <div className="grid gap-3 lg:grid-cols-2">
        <TraceNodeColumn
          title={i18nT("Segments")}
          nodes={trace.nodes.filter((node) => node.depth > 0)}
        />
        <TraceEvidenceList
          title={focusEdge ? i18nT("Provenance records") : i18nT("Evidence")}
          edges={evidenceEdges}
          nodeByKey={nodeByKey}
          emptyLabel={
            focusEdge
              ? defineSourceText("No locator-level records were returned for this focused edge.")
              : defineSourceText("No recorded edges.")
          }
        />
      </div>
    </div>
  );
}

function FocusedProvenanceSummary({
  edge,
  count,
}: {
  edge: LineageEdge;
  count: number;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="border-border bg-muted/30 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border px-2.5 py-2 text-xs">
      {i18nRich(
        "<tag0>{value0}</tag0> <tag1> {value1} aggregate records</tag1> <tag2> {value2} trace records loaded</tag2>",
        {
          value0: edge.edge_type.replace(/_/g, " "),
          tag0: (chunks) => <span className="font-medium">{chunks}</span>,
          value1: edge.edge_count.toLocaleString(getActiveLocale()),
          tag1: (chunks) => (
            <span className="text-muted-foreground">{chunks}</span>
          ),
          value2: count.toLocaleString(getActiveLocale()),
          tag2: (chunks) => (
            <span className="text-muted-foreground">{chunks}</span>
          ),
        },
      )}
      {edge.has_locator_provenance ? (
        <span className="text-muted-foreground">
          {i18nT("locator provenance")}
        </span>
      ) : null}
    </div>
  );
}

function TraceIssue({ status }: { status: TraceStatus }) {
  return (
    <div className="text-muted-foreground flex items-start gap-2 text-xs">
      <StatusIcon code={status.code} />
      <span>{status.message}</span>
    </div>
  );
}

function TraceNodeColumn({
  title,
  nodes,
}: {
  title: string;
  nodes: TraceNode[];
}) {
  const { t: i18nT } = useI18n();
  const sorted = [...nodes].sort((a, b) => a.depth - b.depth);
  return (
    <div className="min-w-0">
      <div className="text-muted-foreground mb-1.5 text-xs font-medium uppercase tracking-wide">
        {title}
      </div>
      {sorted.length === 0 ? (
        <div className="text-muted-foreground text-xs">
          {i18nT("No upstream evidence.")}
        </div>
      ) : (
        <ul className="space-y-1.5">
          {sorted.slice(0, 8).map((node) => (
            <TraceNodeRow key={`${node.kind}:${node.id}`} node={node} />
          ))}
        </ul>
      )}
    </div>
  );
}

function TraceNodeRow({ node }: { node: TraceNode }) {
  const meta = getAssetKindMeta(node.kind);
  const Icon = meta.Icon;
  const label =
    node.state === "restricted"
      ? defineSourceText("Restricted")
      : formatAssetLabel(node.name, node.kind, node.id);
  const content = (
    <>
      <Icon className="text-muted-foreground h-3.5 w-3.5 shrink-0" />
      <span
        className={`min-w-0 truncate text-xs ${
          node.name && node.state !== "restricted" ? "font-medium" : ""
        }`}
        title={label}
      >
        {label}
      </span>
      <TraceNodeBadge node={node} />
    </>
  );

  if (!node.accessible || !node.project_id) {
    return <li className="flex min-w-0 items-center gap-2">{content}</li>;
  }

  return (
    <li className="flex min-w-0 items-center gap-2">
      <Link
        to={meta.detailPath(node.project_id, node.id)}
        className="flex min-w-0 items-center gap-2 hover:underline"
      >
        {content}
      </Link>
    </li>
  );
}

function TraceNodeBadge({ node }: { node: TraceNode }) {
  if (node.state === "deleted") {
    return <Badge tone="danger" label={defineSourceText("Deleted")} />;
  }
  if (node.state === "restricted") {
    return <Badge tone="muted" label={defineSourceText("Restricted")} />;
  }
  if (node.staleness === "stale") {
    return <Badge tone="warn" label={defineSourceText("Stale")} />;
  }
  if (node.staleness === "upstream_pending") {
    return <Badge tone="info" label={defineSourceText("Upstream updating")} />;
  }
  if (node.staleness === "unknown") {
    return <Badge tone="muted" label={defineSourceText("Unknown")} />;
  }
  return <Badge tone="ok" label={defineSourceText("Fresh")} />;
}

function traceEdgeMatchesLineageEdge(
  traceEdge: TraceEdge,
  lineageEdge: LineageEdge,
): boolean {
  return (
    traceEdge.upstream_kind === lineageEdge.upstream_kind &&
    traceEdge.upstream_id === lineageEdge.upstream_id &&
    traceEdge.downstream_kind === lineageEdge.downstream_kind &&
    traceEdge.downstream_id === lineageEdge.downstream_id &&
    traceEdge.edge_type === lineageEdge.edge_type
  );
}

function StatusIcon({ code }: { code: TraceStatusCode }) {
  const className = "mt-0.5 h-3.5 w-3.5 shrink-0";
  if (code === "unauthorized_segment") {
    return <IconLock className={className} />;
  }
  if (code === "deleted_segment" || code === "missing_producer") {
    return <IconTrash className={className} />;
  }
  if (code === "stale_segment") {
    return <IconClock className={className} />;
  }
  return <IconAlertTriangle className={className} />;
}

const BADGE_TONE_CLASSES = {
  ok: "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  warn: "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  info: "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300",
  danger: "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300",
  muted: "border-border bg-muted text-muted-foreground",
} as const;

function Badge({
  tone,
  label,
}: {
  tone: keyof typeof BADGE_TONE_CLASSES;
  label: string;
}) {
  const cls = BADGE_TONE_CLASSES[tone];
  return (
    <span
      className={`ml-auto inline-flex shrink-0 rounded-md border px-1.5 py-0.5 text-caption ${cls}`}
    >
      {label}
    </span>
  );
}
