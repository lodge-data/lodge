import {
  IconAlertTriangle,
  IconCheck,
  IconExternalLink,
  IconGitBranch,
} from "@tabler/icons-react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useRef } from "react";
import { Link } from "react-router-dom";
import type { AssetKind } from "@/modules/workspace/api";
import { formatLocatorBreadcrumb } from "@/modules/workspace/assetLocators";
import { formatAssetLabel } from "@/modules/workspace/format";
import type { TraceEdge, TraceNode, TraceStatus } from "./api";
import { TraceLocatorEmbeds } from "./TraceLocatorEmbeds";
import { traceEndpointHref } from "./traceLinks";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function TraceStatusPill({
  status,
}: {
  status: TraceStatus | undefined;
}) {
  const { t: i18nT } = useI18n();
  const code = status?.code ?? "complete_path";
  const complete = code === "complete_path";
  const Icon = complete ? IconCheck : IconAlertTriangle;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium ${
        complete
          ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
          : "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
      }`}
    >
      <Icon className="h-3.5 w-3.5" />
      {complete ? i18nT("Complete") : i18nT("Partial")}
    </span>
  );
}

export function TraceEvidenceList({
  title,
  edges,
  nodeByKey,
  emptyLabel,
}: {
  title: string;
  edges: TraceEdge[];
  nodeByKey: Map<string, TraceNode>;
  emptyLabel: string;
}) {
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const shouldVirtualize = edges.length > 30;
  // eslint-disable-next-line react-hooks/incompatible-library
  const rowVirtualizer = useVirtualizer({
    count: edges.length,
    getScrollElement: () => scrollerRef.current,
    estimateSize: () => 104,
    overscan: 8,
  });
  return (
    <div className="min-w-0">
      <div className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">
        {title}
      </div>
      {edges.length === 0 ? (
        <div className="text-xs text-muted-foreground">{emptyLabel}</div>
      ) : !shouldVirtualize ? (
        <div className="max-h-[560px] overflow-y-auto pr-1">
          <ul className="space-y-2">
            {edges.map((edge) => (
              <li key={edge.id}>
                <TraceEvidenceRow
                  edge={edge}
                  upstream={nodeByKey.get(
                    `${edge.upstream_kind}:${edge.upstream_id}`,
                  )}
                  downstream={nodeByKey.get(
                    `${edge.downstream_kind}:${edge.downstream_id}`,
                  )}
                />
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <div ref={scrollerRef} className="max-h-[560px] overflow-y-auto pr-1">
          <ul
            className="relative"
            style={{ height: rowVirtualizer.getTotalSize() }}
          >
            {rowVirtualizer.getVirtualItems().map((virtualRow) => {
              const edge = edges[virtualRow.index];
              return (
                <li
                  key={edge.id}
                  ref={rowVirtualizer.measureElement}
                  data-index={virtualRow.index}
                  className="absolute left-0 top-0 w-full pb-2"
                  style={{ transform: `translateY(${virtualRow.start}px)` }}
                >
                  <TraceEvidenceRow
                    edge={edge}
                    upstream={nodeByKey.get(
                      `${edge.upstream_kind}:${edge.upstream_id}`,
                    )}
                    downstream={nodeByKey.get(
                      `${edge.downstream_kind}:${edge.downstream_id}`,
                    )}
                  />
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

function TraceEvidenceRow({
  edge,
  upstream,
  downstream,
}: {
  edge: TraceEdge;
  upstream: TraceNode | undefined;
  downstream: TraceNode | undefined;
}) {
  const source = formatLocatorBreadcrumb(edge.upstream_kind, edge.locator);
  const target = formatLocatorBreadcrumb(
    edge.downstream_kind,
    edge.target_locator,
  );
  const sourceHref = traceEndpointHref({
    kind: edge.upstream_kind,
    id: edge.upstream_id,
    node: upstream,
    locator: edge.locator,
  });
  const targetHref = traceEndpointHref({
    kind: edge.downstream_kind,
    id: edge.downstream_id,
    node: downstream,
    locator: edge.target_locator,
  });
  const { t: i18nT } = useI18n();
  const action = edge.ai_provenance?.action;
  const tool = edge.ai_provenance?.tool_name;
  const snapshots = edge.evidence.source_snapshot_count;
  const latestSnapshot = edge.evidence.latest_source_transaction_id;
  return (
    <div className="rounded-md border border-border px-2.5 py-2">
      <div className="flex min-w-0 items-center gap-2">
        <IconGitBranch className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        <span className="min-w-0 truncate text-caption font-medium">
          {endpointLabel(upstream, edge.upstream_kind, edge.upstream_id)}
          {" -> "}
          {endpointLabel(downstream, edge.downstream_kind, edge.downstream_id)}
        </span>
      </div>
      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-caption text-muted-foreground">
        <span>{edge.edge_type.replace(/_/g, " ")}</span>
        {action ? <span>{action.replace(/_/g, " ")}</span> : null}
        {tool ? <span>{tool}</span> : null}
        {source ? <span>{source}</span> : null}
        {snapshots > 0 && latestSnapshot ? (
          <span title={latestSnapshot}>
            {i18nT("{value0} snapshots, latest {value1}", {
              value0: snapshots,
              value1: latestSnapshot.slice(0, 8),
            })}
          </span>
        ) : null}
        {target ? <span>{target}</span> : null}
      </div>
      <TraceLocatorEmbeds
        edge={edge}
        upstream={upstream}
        downstream={downstream}
      />
      {(sourceHref || targetHref || edge.conversation_id) && (
        <div className="mt-2 flex flex-wrap gap-2">
          {sourceHref && (
            <TraceEndpointLink href={sourceHref} label={defineSourceText("Open source")} />
          )}
          {targetHref && (
            <TraceEndpointLink href={targetHref} label={defineSourceText("Open target")} />
          )}
          {edge.conversation_id && downstream?.project_id ? (
            <TraceEndpointLink
              href={`/projects/${downstream.project_id}/research?conversation=${edge.conversation_id}`}
              label={defineSourceText("Open chat")}
            />
          ) : null}
        </div>
      )}
    </div>
  );
}

function TraceEndpointLink({ href, label }: { href: string; label: string }) {
  return (
    <Link
      to={href}
      className="inline-flex items-center gap-1 rounded-md border border-border px-1.5 py-0.5 text-caption text-muted-foreground transition-colors hover:text-foreground"
    >
      <IconExternalLink className="h-3 w-3" />
      {label}
    </Link>
  );
}

function endpointLabel(
  node: TraceNode | undefined,
  kind: AssetKind,
  id: string,
): string {
  if (node?.state === "restricted") return defineSourceText("restricted");
  if (node?.state === "deleted") return defineSourceText("deleted");
  return formatAssetLabel(node?.name, kind, id);
}
