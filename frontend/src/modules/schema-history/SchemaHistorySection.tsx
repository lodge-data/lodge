import {
  IconArrowRight,
  IconClock,
  IconColumns,
  IconMinus,
  IconPlus,
} from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";
import { cn } from "@/lib/utils";

interface SchemaColumn {
  name: string;
  type: string | null;
}

interface SchemaTypeChange {
  name: string;
  from_type: string | null;
  to_type: string | null;
}

interface SchemaDiff {
  added: SchemaColumn[];
  removed: SchemaColumn[];
  type_changed: SchemaTypeChange[];
}

interface SchemaSnapshot {
  id: string;
  captured_at: string;
  schema: SchemaColumn[];
  diff: SchemaDiff;
}

interface SchemaHistoryResponse {
  snapshots: SchemaSnapshot[];
}

interface Props {
  tableId: string | undefined;
  compact?: boolean;
}

/** Compact, newest-first DataTable schema history. */
export function SchemaHistorySection({ tableId, compact = false }: Props) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<
    | { status: "loading" }
    | { status: "ready"; snapshots: SchemaSnapshot[] }
    | { status: "error"; message: LocalizedText }
  >({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    if (!tableId) return;
    queueMicrotask(() => {
      if (!cancelled) setState({ status: "loading" });
    });
    apiFetch<SchemaHistoryResponse>(`/tables/${tableId}/schema-history`)
      .then((data) => {
        if (!cancelled)
          setState({ status: "ready", snapshots: data.snapshots });
      })
      .catch((err) => {
        if (!cancelled)
          setState({
            status: "error",
            message:
              err instanceof Error
                ? err.message
                : defineText("Failed to load history"),
          });
      });
    return () => {
      cancelled = true;
    };
  }, [tableId]);

  if (!tableId) return null;
  if (state.status === "loading") return null;
  if (state.status === "error") {
    return (
      <div className={cn(!compact && "mt-4 max-w-2xl")}>
        <Card data-testid="schema-history-section">
          <CardContent className="text-destructive py-4 text-sm">
            {i18nT(state.message)}
          </CardContent>
        </Card>
      </div>
    );
  }
  if (state.snapshots.length === 0) return null;

  return (
    <div className={cn(!compact && "mt-4 max-w-2xl")}>
      <Card
        className={cn(compact && "gap-2 rounded-md py-2")}
        data-testid="schema-history-section"
      >
        <CardHeader className={cn(compact && "px-3")}>
          <CardTitle
            className={cn("flex items-center gap-2", compact && "text-sm")}
          >
            <IconColumns className="h-4 w-4" />
            {i18nT("Schema history")}
          </CardTitle>
        </CardHeader>
        <CardContent
          className={cn(
            "max-h-[24rem] overflow-auto pr-2",
            compact && "max-h-64 px-3",
          )}
          onWheel={handoffWheelAtBoundary}
        >
          <ul
            className={cn("space-y-4", compact && "space-y-2")}
            data-testid="schema-history-list"
          >
            {state.snapshots.map((snap, idx) => (
              <SnapshotRow
                key={snap.id}
                snapshot={snap}
                isZeroPoint={idx === state.snapshots.length - 1}
                compact={compact}
              />
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}

function SnapshotRow({
  snapshot,
  isZeroPoint,
  compact,
}: {
  snapshot: SchemaSnapshot;
  isZeroPoint: boolean;
  compact: boolean;
}) {
  const { t: i18nT } = useI18n();
  const { diff } = snapshot;
  const hasChanges =
    diff.added.length + diff.removed.length + diff.type_changed.length > 0;
  const changeCount =
    diff.added.length + diff.removed.length + diff.type_changed.length;
  return (
    <li
      className={cn("border-border rounded-md border p-3", compact && "p-2")}
      data-testid={`schema-snap-${snapshot.id}`}
    >
      <div className="text-muted-foreground flex items-center gap-2 text-caption uppercase tracking-wide">
        <IconClock className="h-3 w-3" />
        {new Date(snapshot.captured_at).toLocaleString(getActiveLocale())}
        {isZeroPoint && (
          <span className="italic">{i18nT("initial capture")}</span>
        )}
      </div>
      {isZeroPoint ? (
        <p className="text-muted-foreground mt-2 text-xs">
          {i18nT(
            "{count, plural, one {# column captured} other {# columns captured}}",
            { count: snapshot.schema.length },
          )}
        </p>
      ) : hasChanges ? (
        <details className="mt-2">
          <summary className="text-muted-foreground cursor-pointer text-xs">
            {i18nT(
              "{count, plural, one {Review # schema change} other {Review # schema changes}}",
              { count: changeCount },
            )}
          </summary>
          <div
            className="mt-2 flex max-h-32 flex-wrap gap-1 overflow-auto pr-1"
            onWheel={handoffWheelAtBoundary}
          >
            {diff.added.map((c) => (
              <DiffChip
                key={`add-${c.name}`}
                icon={<IconPlus className="h-3 w-3" />}
                color="emerald"
                testId={`schema-diff-added-${c.name}`}
              >
                {c.name}
                {c.type && (
                  <span className="ml-1 text-[9.5px] opacity-80">{c.type}</span>
                )}
              </DiffChip>
            ))}
            {diff.removed.map((c) => (
              <DiffChip
                key={`rm-${c.name}`}
                icon={<IconMinus className="h-3 w-3" />}
                color="rose"
                testId={`schema-diff-removed-${c.name}`}
              >
                {c.name}
              </DiffChip>
            ))}
            {diff.type_changed.map((c) => (
              <DiffChip
                key={`tc-${c.name}`}
                icon={<IconArrowRight className="h-3 w-3" />}
                color="amber"
                testId={`schema-diff-type-${c.name}`}
              >
                {c.name}: {c.from_type ?? "?"} → {c.to_type ?? "?"}
              </DiffChip>
            ))}
          </div>
        </details>
      ) : null}
      <details className="mt-2">
        <summary className="text-muted-foreground cursor-pointer text-caption">
          {i18nT(
            "{count, plural, one {Full schema (# column)} other {Full schema (# columns)}}",
            {
              count: snapshot.schema.length,
            },
          )}
        </summary>
        <ul className="mt-1 max-h-[12rem] space-y-0.5 overflow-auto pr-1">
          {snapshot.schema.map((c) => (
            <li
              key={c.name}
              className="flex items-center gap-2 font-mono text-caption"
            >
              <span className="text-foreground">{c.name}</span>
              <span className="text-muted-foreground">{c.type ?? ""}</span>
            </li>
          ))}
        </ul>
      </details>
    </li>
  );
}

function DiffChip({
  icon,
  color,
  testId,
  children,
}: {
  icon: React.ReactNode;
  color: "emerald" | "rose" | "amber";
  testId?: string;
  children: React.ReactNode;
}) {
  const classes = {
    emerald: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20",
    rose: "bg-rose-500/10 text-rose-400 border-rose-500/20",
    amber: "bg-amber-500/10 text-amber-400 border-amber-500/20",
  }[color];
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption ${classes}`}
      data-testid={testId}
    >
      {icon}
      {children}
    </span>
  );
}
