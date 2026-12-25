import { IconLoader2 } from "@tabler/icons-react";
import { lazy, Suspense, useEffect, useMemo, useRef } from "react";
import * as Y from "yjs";
import { NetworkCanvas } from "@/modules/network-analysis/NetworkCanvas";
import type { GraphEdge, GraphNode } from "@/modules/network-analysis/types";
import type { SpreadsheetPresenceSelection } from "@/modules/spreadsheet/useSpreadsheetPresence";
import { defineSourceText, useI18n, type LocalizedText } from "@/lib/i18n";

const UniverMount = lazy(() =>
  import("@/modules/spreadsheet/UniverMount").then((module) => ({
    default: module.UniverMount,
  })),
);

export function ReadOnlyGridPreview({
  columns,
  rows,
  highlightLabel,
}: {
  columns: string[];
  rows: { key: string; values: string[]; highlighted?: boolean }[];
  highlightLabel?: string;
}) {
  const gridTemplateColumns = `repeat(${Math.max(columns.length, 1)}, minmax(9rem, 1fr))`;
  return (
    <div className="overflow-auto rounded-sm border border-border bg-background">
      {highlightLabel ? (
        <div className="border-b border-amber-500/30 bg-amber-500/10 px-2 py-1 text-caption font-medium text-amber-800">
          {highlightLabel}
        </div>
      ) : null}
      <div
        className="grid min-w-max border-b border-border bg-muted/40"
        style={{ gridTemplateColumns }}
      >
        {columns.map((column) => (
          <div
            key={column}
            className="border-r border-border px-2 py-1.5 font-mono text-caption font-semibold uppercase text-muted-foreground last:border-r-0"
          >
            {column}
          </div>
        ))}
      </div>
      {rows.map((row) => (
        <div
          key={row.key}
          className={`grid min-w-max border-b last:border-b-0 ${
            row.highlighted
              ? "border-amber-500/50 bg-amber-500/15 ring-1 ring-inset ring-amber-500/70"
              : "border-border"
          }`}
          style={{ gridTemplateColumns }}
        >
          {columns.map((column, index) => (
            <div
              key={`${row.key}:${column}`}
              className="min-h-9 border-r border-border px-2 py-1.5 font-mono text-label leading-5 last:border-r-0"
            >
              <span className="line-clamp-3 break-words">
                {row.values[index] ?? ""}
              </span>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

export function ReadOnlyTextPreview({ text }: { text: string }) {
  const parts = markedTextParts(text);
  return (
    <div className="max-h-80 overflow-auto bg-background text-xs leading-5 text-foreground">
      <pre className="whitespace-pre-wrap font-mono">
        {parts.map((part, index) =>
          part.highlighted ? (
            <mark
              key={index}
              className="rounded-[2px] bg-amber-300/35 px-0.5 text-inherit ring-1 ring-amber-500/45"
            >
              {part.text}
            </mark>
          ) : (
            <span key={index}>{part.text}</span>
          ),
        )}
      </pre>
    </div>
  );
}

export function ReadOnlyRowsPreview({
  rows,
}: {
  rows: { key: string; label: string; value: string }[];
}) {
  return (
    <div className="max-h-80 overflow-auto bg-background text-xs">
      <dl className="grid gap-px overflow-hidden rounded-sm border border-border/70 bg-border/70">
        {rows.map((row) => (
          <div
            key={row.key}
            className="grid grid-cols-[minmax(6rem,0.28fr)_minmax(0,1fr)] gap-2 bg-background px-2 py-1.5"
          >
            <dt className="truncate font-mono text-muted-foreground">
              {row.label}
            </dt>
            <dd className="min-w-0 whitespace-pre-wrap break-words font-mono">
              {row.value}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export function ReadOnlyMessagePreview({
  message,
}: {
  message: LocalizedText;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="max-h-80 overflow-auto bg-background py-1 text-xs text-muted-foreground">
      {i18nT(message)}
    </div>
  );
}

export function ReadOnlyLoadingPreview({ label }: { label: string }) {
  return (
    <div className="flex min-h-20 items-center justify-center gap-2 bg-background text-xs text-muted-foreground">
      <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
      {label}
    </div>
  );
}

export function ReadOnlyNetworkPreview({
  nodes,
  edges,
  selectedNodeId,
}: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedNodeId: string | null;
}) {
  return (
    <div className="h-72 overflow-hidden bg-background">
      <NetworkCanvas
        showLabels
        nodes={nodes}
        edges={edges}
        highlightedPath={selectedNodeId ? [selectedNodeId] : []}
        selectedNodeId={selectedNodeId}
        onNodeClick={() => undefined}
        onNodeRightClick={() => undefined}
        onBackgroundClick={() => undefined}
        focusNodeId={selectedNodeId}
        shapeMode="entity_type"
      />
    </div>
  );
}

function markedTextParts(
  text: string,
): { text: string; highlighted: boolean }[] {
  const startMarker = ">>> LOCATED REGION START >>>";
  const endMarker = "<<< LOCATED REGION END <<<";
  const start = text.indexOf(startMarker);
  const end = text.indexOf(endMarker);
  if (start < 0 || end < 0 || end <= start)
    return [{ text, highlighted: false }];
  const highlightedStart = start + startMarker.length;
  return [
    { text: text.slice(0, start), highlighted: false },
    { text: text.slice(highlightedStart, end), highlighted: true },
    { text: text.slice(end + endMarker.length), highlighted: false },
  ].filter((part) => part.text.length > 0);
}

export function ReadOnlySpreadsheetPreview({
  workspaceId,
  stateJson,
  selection,
}: {
  workspaceId: string;
  stateJson: Record<string, unknown>;
  selection: SpreadsheetPresenceSelection | null;
}) {
  const { t: i18nT } = useI18n();
  const document = useMemo(() => new Y.Doc(), []);
  const suppressAutosaveRef = useRef(true);
  const jumpToSelectionRef = useRef<
    ((selection: SpreadsheetPresenceSelection) => void) | null
  >(null);

  useEffect(() => {
    if (!selection) return;
    let attempts = 0;
    const timer = window.setInterval(() => {
      attempts += 1;
      if (jumpToSelectionRef.current) {
        jumpToSelectionRef.current(selection);
        window.clearInterval(timer);
      }
      if (attempts > 40) window.clearInterval(timer);
    }, 50);
    return () => window.clearInterval(timer);
  }, [selection]);

  return (
    <div className="relative h-80 overflow-hidden bg-background">
      <Suspense
        fallback={
          <div className="flex h-full items-center justify-center gap-2 text-muted-foreground">
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            {i18nT("Loading spreadsheet")}
          </div>
        }
      >
        <div className="h-full">
          <UniverMount
            workspaceId={workspaceId}
            initialStateJson={stateJson}
            realtimeDocument={document}
            realtimeSynced
            peers={[]}
            localUser={{ userId: defineSourceText("read-only-preview"), name: defineSourceText("Preview") }}
            publishSelection={() => undefined}
            publishActivity={() => undefined}
            jumpToSelectionRef={jumpToSelectionRef}
            suppressAutosaveRef={suppressAutosaveRef}
            readOnly
          />
        </div>
      </Suspense>
    </div>
  );
}
