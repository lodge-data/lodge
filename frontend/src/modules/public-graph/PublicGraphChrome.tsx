import {
  IconArrowDownLeft,
  IconArrowUpRight,
  IconLoader2,
  IconRoute,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { formatNumber } from "@/lib/format";
import type { GraphNode } from "@/modules/network-analysis/types";
import type { PublicNodeConnection } from "./usePublicNodeConnections";
import { useI18n } from "@/lib/i18n";

export function PublicNodeInspector({
  node,
  connections,
  connectionsLoading,
  connectionsError,
  connectionsHaveMore,
  onSelectConnection,
  onExpand,
  onClose,
}: {
  node: GraphNode;
  connections: PublicNodeConnection[];
  connectionsLoading: boolean;
  connectionsError: string | null;
  connectionsHaveMore: boolean;
  onSelectConnection: (nodeId: string) => void;
  onExpand: () => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <aside className="absolute bottom-0 right-0 top-0 z-20 w-64 border-l border-white/10 bg-zinc-950/95 p-3 text-xs shadow-xl backdrop-blur">
      <button
        type="button"
        onClick={onClose}
        className="float-right rounded px-1 text-zinc-400 hover:bg-white/10 hover:text-white"
        aria-label={i18nT("Close node details")}
      >
        ×
      </button>
      <div className="pr-5 font-medium text-zinc-100">{node.label}</div>
      <div className="mt-1 capitalize text-zinc-400">
        {node.entity_type.replace(/_/g, " ")}
      </div>
      <dl className="mt-4 grid grid-cols-[1fr_auto] gap-y-1.5 text-zinc-400">
        <dt>{i18nT("Connections")}</dt>
        <dd className="text-zinc-200">{formatNumber(node.metrics.degree)}</dd>
        <dt>{i18nT("Mentions")}</dt>
        <dd className="text-zinc-200">{formatNumber(node.mention_count)}</dd>
        <dt>{i18nT("Source records")}</dt>
        <dd className="text-zinc-200">
          {formatNumber(node.source_document_count)}
        </dd>
      </dl>
      <Button size="sm" className="mt-4 w-full" onClick={onExpand}>
        <IconRoute size={14} className="mr-1.5" />
        {i18nT("Show neighborhood")}
      </Button>
      <div className="mt-4 border-t border-white/10 pt-3">
        <div className="mb-1.5 font-medium text-zinc-200">
          {i18nT("Connections")}
        </div>
        {connectionsLoading && (
          <div className="flex items-center gap-1.5 py-2 text-zinc-500">
            <IconLoader2 size={13} className="animate-spin" />
            {i18nT("Loading")}
          </div>
        )}
        {connectionsError && (
          <p className="py-2 text-red-300">{connectionsError}</p>
        )}
        {!connectionsLoading &&
          !connectionsError &&
          connections.length === 0 && (
            <p className="py-2 text-zinc-500">
              {i18nT("No mapped connections.")}
            </p>
          )}
        <div className="max-h-[calc(100vh-285px)] overflow-y-auto">
          {connections.map((connection) => {
            const DirectionIcon =
              connection.direction === "outgoing"
                ? IconArrowUpRight
                : IconArrowDownLeft;
            return (
              <button
                key={`${connection.node.id}:${connection.relationshipType}:${connection.direction}`}
                type="button"
                onClick={() => onSelectConnection(connection.node.id)}
                className="block w-full border-b border-white/5 px-1 py-2 text-left hover:bg-white/5 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-cyan-400"
              >
                <span className="block truncate text-zinc-200">
                  {connection.node.label}
                </span>
                <span className="mt-0.5 flex items-center gap-1 truncate text-caption text-zinc-500">
                  <DirectionIcon size={11} className="shrink-0" />
                  {connection.relationshipType.replace(/_/g, " ")}
                </span>
              </button>
            );
          })}
        </div>
        {connectionsHaveMore && (
          <p className="mt-1.5 text-caption text-zinc-500">
            {i18nT("Showing the highest-ranked mapped connections.")}
          </p>
        )}
      </div>
    </aside>
  );
}

export function CompactSelect({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<[string, string]>;
}) {
  return (
    <select
      aria-label={label}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      className="h-7 border border-white/15 bg-zinc-900 px-1.5 text-caption text-zinc-200 outline-none focus:border-cyan-400"
    >
      {options.map(([optionValue, optionLabel]) => (
        <option key={optionValue} value={optionValue}>
          {optionLabel}
        </option>
      ))}
    </select>
  );
}
