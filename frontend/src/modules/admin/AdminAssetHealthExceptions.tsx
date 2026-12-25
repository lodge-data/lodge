import {
  IconActivity,
  IconArchive,
  IconClock,
  IconExternalLink,
  IconFolder,
  IconInfoCircle,
} from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import {
  DataTable,
  type DataTableColumn,
  type DataTableSortDirection,
} from "@/components/admin/DataTable";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { formatDateTime, formatNumber, formatRelativeAge } from "@/lib/format";
import { cn } from "@/lib/utils";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";

import type { AssetHealthExceptionAssetRow } from "./assetHealthTypes";
import { defineSourceText, sourceText, useI18n } from "@/lib/i18n";

type SortKey =
  "status" | "asset" | "project" | "kind" | "updated_at" | "computed_at";
type StatusFilter = "all" | "unknown" | "empty" | "isolated";

export function AdminAssetHealthExceptions({
  rows,
  loading,
  error,
}: {
  rows: AssetHealthExceptionAssetRow[];
  loading: boolean;
  error: string | null;
}) {
  const { t: i18nT } = useI18n();
  const canOpenScheduledTasks = useAdminCan().canOpen("/admin/scheduled-tasks");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [sort, setSort] = useState<{
    key: SortKey;
    direction: DataTableSortDirection;
  }>({ key: "status", direction: "asc" });

  const counts = useMemo(() => {
    let unknown = 0;
    let empty = 0;
    let isolated = 0;
    for (const row of rows) {
      if (row.status === "unknown") unknown += 1;
      if (row.status === "empty") empty += 1;
      if (row.status === "isolated") isolated += 1;
    }
    return {
      all: rows.length,
      unknown,
      empty,
      isolated,
    };
  }, [rows]);

  const filteredRows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const filtered = rows.filter((row) => {
      if (statusFilter !== "all" && row.status !== statusFilter) return false;
      if (!needle) return true;
      const kindMeta = getAssetKindMeta(row.kind);
      return [
        row.asset_name ?? "",
        row.asset_id,
        row.project_name ?? "",
        row.project_id,
        row.status,
        row.status === "unknown" ? "not computed health task worker" : "",
        row.status === "empty" ? "empty zero size blank no content" : "",
        row.status === "isolated"
          ? "no lineage yet disconnected independent standalone"
          : "",
        kindMeta.displayName,
      ]
        .join(" ")
        .toLowerCase()
        .includes(needle);
    });
    return [...filtered].sort((a, b) =>
      compareRows(a, b, sort.key, sort.direction),
    );
  }, [rows, search, sort, statusFilter]);

  const columns = useMemo<DataTableColumn<AssetHealthExceptionAssetRow>[]>(
    () => [
      {
        key: "status",
        header: defineSourceText("State"),
        sortable: true,
        cell: (row) => <StatusBadge status={row.status} />,
      },
      {
        key: "asset",
        header: defineSourceText("Asset"),
        sortable: true,
        cell: (row) => (
          <div className="min-w-0">
            <Link
              to={row.detail_url}
              className="truncate font-medium text-foreground hover:underline"
              title={row.asset_name ?? row.asset_id}
            >
              {row.asset_name || i18nT("Untitled asset")}
            </Link>
            <div className="mt-0.5 font-mono text-caption text-muted-foreground">
              {row.asset_id.slice(0, 8)}
            </div>
          </div>
        ),
      },
      {
        key: "project",
        header: defineSourceText("Project"),
        sortable: true,
        cell: (row) => (
          <div className="min-w-0">
            <Link
              to={`/projects/${row.project_id}/workspace`}
              className="truncate text-foreground hover:underline"
              title={row.project_name ?? row.project_id}
            >
              {row.project_name || i18nT("Unknown project")}
            </Link>
            <div className="mt-0.5 font-mono text-caption text-muted-foreground">
              {row.project_id.slice(0, 8)}
            </div>
          </div>
        ),
      },
      {
        key: "kind",
        header: defineSourceText("Type"),
        sortable: true,
        cell: (row) => {
          const meta = getAssetKindMeta(row.kind);
          const Icon = meta.Icon;
          return (
            <div className="inline-flex items-center gap-1.5">
              <Icon className="h-3.5 w-3.5 text-muted-foreground" />
              <span>{i18nT(meta.displayName)}</span>
            </div>
          );
        },
      },
      {
        key: "computed_at",
        header: defineSourceText("Health run"),
        sortable: true,
        cell: (row) => (
          <div
            className="text-muted-foreground"
            title={formatDateTime(row.computed_at)}
          >
            {row.computed_at
              ? formatRelativeAge(row.computed_at)
              : i18nT("Never")}
          </div>
        ),
      },
      {
        key: "updated_at",
        header: defineSourceText("Asset updated"),
        sortable: true,
        cell: (row) => (
          <div
            className="text-muted-foreground"
            title={formatDateTime(row.updated_at)}
          >
            {formatRelativeAge(row.updated_at)}
          </div>
        ),
      },
    ],
    [i18nT],
  );

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden rounded border border-border">
      {error && (
        <div className="border-b border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}
      <DataTable
        columns={columns}
        rows={filteredRows}
        rowKey={(row) => `${row.kind}:${row.asset_id}:${row.status}`}
        loading={loading}
        emptyState={
          rows.length === 0
            ? "No uncomputed assets or standalone lineage states."
            : "No assets match the current search."
        }
        search={{
          value: search,
          onChange: setSearch,
          placeholder: i18nT("Search exception assets..."),
        }}
        toolbar={
          <div className="inline-flex overflow-hidden rounded border border-border bg-background">
            <FilterButton
              active={statusFilter === "all"}
              label={defineSourceText("All")}
              count={counts.all}
              onClick={() => setStatusFilter("all")}
            />
            <FilterButton
              active={statusFilter === "unknown"}
              label={defineSourceText("Not computed")}
              count={counts.unknown}
              onClick={() => setStatusFilter("unknown")}
            />
            <FilterButton
              active={statusFilter === "empty"}
              label={defineSourceText("Empty assets")}
              count={counts.empty}
              onClick={() => setStatusFilter("empty")}
            />
            <FilterButton
              active={statusFilter === "isolated"}
              label={defineSourceText("No lineage yet")}
              count={counts.isolated}
              onClick={() => setStatusFilter("isolated")}
            />
          </div>
        }
        sort={{ value: sort, onChange: (next) => setSort(next as typeof sort) }}
        rowActions={(row) => (
          <>
            <IconAction
              to={row.detail_url}
              label={defineSourceText("Open asset")}
              icon={<IconExternalLink size={13} />}
            />
            <IconAction
              to={`/projects/${row.project_id}/workspace`}
              label={defineSourceText("Open workspace")}
              icon={<IconFolder size={13} />}
            />
            {canOpenScheduledTasks && (
              <IconAction
                to="/admin/scheduled-tasks"
                label={defineSourceText("Run health task")}
                icon={<IconActivity size={13} />}
              />
            )}
          </>
        )}
      />
    </div>
  );
}

function FilterButton({
  active,
  label,
  count,
  onClick,
}: {
  active: boolean;
  label: string;
  count: number;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "border-r border-border px-2 py-1 text-caption last:border-r-0 hover:bg-surface-hover",
        active
          ? "bg-accent text-foreground"
          : "text-muted-foreground hover:text-foreground",
      )}
    >
      {label} <span className="font-mono">{formatNumber(count)}</span>
    </button>
  );
}

function StatusBadge({
  status,
}: {
  status: AssetHealthExceptionAssetRow["status"];
}) {
  const { t: i18nT } = useI18n();
  const isUnknown = status === "unknown";
  const isEmpty = status === "empty";
  return (
    <div className="min-w-36">
      <div
        className={cn(
          "inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-caption font-medium",
          isUnknown
            ? "bg-zinc-500/10 text-zinc-700 dark:text-zinc-200"
            : isEmpty
              ? "bg-amber-500/10 text-amber-700 dark:text-amber-200"
              : "bg-sky-500/10 text-sky-700 dark:text-sky-200",
        )}
      >
        {isUnknown ? (
          <IconClock className="h-3 w-3" />
        ) : isEmpty ? (
          <IconArchive className="h-3 w-3" />
        ) : (
          <IconInfoCircle className="h-3 w-3" />
        )}
        {isUnknown
          ? i18nT("Not computed")
          : isEmpty
            ? i18nT("Empty asset")
            : i18nT("No lineage yet")}
      </div>
      <div className="mt-1 text-caption text-muted-foreground">
        {isUnknown
          ? i18nT("Run health compute")
          : isEmpty
            ? i18nT("No measured content")
            : i18nT("May be normal")}
      </div>
    </div>
  );
}

function IconAction({
  to,
  label,
  icon,
}: {
  to: string;
  label: string;
  icon: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Link
          to={to}
          className="inline-flex h-8 items-center justify-center rounded px-2 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
          aria-label={label}
        >
          {icon}
        </Link>
      </TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

function compareRows(
  a: AssetHealthExceptionAssetRow,
  b: AssetHealthExceptionAssetRow,
  key: SortKey,
  direction: DataTableSortDirection,
): number {
  const dir = direction === "asc" ? 1 : -1;
  if (key === "status") {
    return (statusWeight(a.status) - statusWeight(b.status)) * dir;
  }
  if (key === "updated_at" || key === "computed_at") {
    return (timestamp(a[key]) - timestamp(b[key])) * dir;
  }
  if (key === "kind") {
    return (
      sourceText(getAssetKindMeta(a.kind).displayName).localeCompare(
        sourceText(getAssetKindMeta(b.kind).displayName),
      ) * dir
    );
  }
  if (key === "project") {
    return (
      (a.project_name ?? a.project_id).localeCompare(
        b.project_name ?? b.project_id,
      ) * dir
    );
  }
  return (
    (a.asset_name ?? a.asset_id).localeCompare(b.asset_name ?? b.asset_id) * dir
  );
}

function statusWeight(status: AssetHealthExceptionAssetRow["status"]): number {
  if (status === "unknown") return 0;
  if (status === "empty") return 1;
  return 2;
}

function timestamp(value: string | null): number {
  return value ? new Date(value).getTime() || 0 : 0;
}
