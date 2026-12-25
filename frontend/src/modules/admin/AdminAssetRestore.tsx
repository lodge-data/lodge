/**
 * AdminAssetRestore
 *
 * Cross-kind discovery surface for archived assets. Operators
 * land here to answer "what's archived right now and how do I
 * bring it back?" without knowing the asset kind ahead of time.
 *
 * Wires:
 *   GET  /admin/dr/asset-restore/archived    list of archived rows
 *   POST /assets/{kind}/{id}/restore         existing restore action
 *
 * Per-version restore + object-blob versioning UIs are out of
 * scope here; the list rows carry a `versions_url` so a
 * later change can link to per-kind version-history modals.
 */

import {
  IconArchive,
  IconLoader2,
  IconRefresh,
  IconRestore,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  DataTable,
  type DataTableColumn,
  type DataTableSortDirection,
} from "@/components/admin/DataTable";
import { Button } from "@/components/ui/button";
import {
  MultiSelectPopover,
  type MultiSelectOption,
} from "@/components/ui/multi-select-popover";
import { Separator } from "@/components/ui/separator";
import { formatDateTime, formatRelativeAge } from "@/lib/format";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  defineSourceText,
  sourceText,
  useI18n,
  defineText,
} from "@/lib/i18n";

interface ArchivedRow {
  kind: string;
  asset_id: string;
  name: string;
  project_id: string | null;
  project_name: string | null;
  archived_at: string;
  restore_url: string;
  versions_url: string | null;
}

interface ArchivedResponse {
  rows: ArchivedRow[];
  truncated: boolean;
}

function kindLabel(kind: string): string {
  return sourceText(getAssetKindMeta(kind).displayName);
}

type SortKey = "kind" | "name" | "archived_at" | "project_name";

export function AdminAssetRestore() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [rows, setRows] = useState<ArchivedRow[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [selectedKinds, setSelectedKinds] = useState<string[]>([]);
  const [sort, setSort] = useState<{
    key: SortKey;
    direction: DataTableSortDirection;
  }>({ key: "archived_at", direction: "desc" });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busyKeys, setBusyKeys] = useState<Set<string>>(new Set());
  const [restoreMessage, setRestoreMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<ArchivedResponse>(
        "/admin/dr/asset-restore/archived",
      );
      setRows(data.rows);
      setTruncated(data.truncated);
      setSelected((prev) => {
        const liveKeys = new Set(data.rows.map(rowKey));
        const next = new Set<string>();
        for (const key of prev) if (liveKeys.has(key)) next.add(key);
        return next;
      });
    } catch (e: unknown) {
      setError(
        e instanceof Error ? e.message : defineSourceText("Failed to load archived assets"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const restoreRows = useCallback(
    async (items: ArchivedRow[], options?: { confirmed?: boolean }) => {
      if (items.length === 0) return;
      // Confirm before performing a state-changing action via the
      // styled confirm dialog every other admin page uses — the
      // restore is reversible (re-archive flips it back) but
      // surfacing the asset to active users without their
      // knowledge is a real surprise vector.
      const single = items.length === 1 ? items[0] : null;
      const label = single ? kindLabel(single.kind) : defineSourceText("assets");
      if (
        !options?.confirmed &&
        !(await confirm({
          title: single
            ? defineText("Restore this {value0}?", { value0: label })
            : defineText("Restore {value0} assets?", { value0: items.length }),
          description: single
            ? defineText(
                '"{value0}" will become visible to its project\'s users again.',
                { value0: single.name },
              )
            : defineText(
                "Each selected asset will become visible in its project workspace again.",
              ),
        }))
      ) {
        return;
      }
      const keys = new Set(items.map(rowKey));
      setBusyKeys((prev) => new Set([...prev, ...keys]));
      setRestoreMessage(null);
      let ok = 0;
      let failed = 0;
      try {
        for (const row of items) {
          try {
            await apiFetch<void>(row.restore_url.replace(/^\/api/, ""), {
              method: "POST",
            });
            ok += 1;
          } catch {
            failed += 1;
          }
        }
        if (failed === 0) {
          const message = single
            ? defineSourceText("Restored {value0} \"{value1}\".", { value0: label, value1: single.name })
            : defineSourceText("Restored {value0} assets.", { value0: ok });
          setRestoreMessage(message);
          toast.success(message);
        } else {
          const message = defineSourceText("Restored {value0}, failed {value1}.", { value0: ok, value1: failed });
          setError(message);
          toast.warning(message);
        }
        setSelected((prev) => {
          const next = new Set(prev);
          for (const key of keys) next.delete(key);
          return next;
        });
        await load();
      } finally {
        setBusyKeys((prev) => {
          const next = new Set(prev);
          for (const key of keys) next.delete(key);
          return next;
        });
      }
    },
    [confirm, load],
  );

  const kindOptions = useMemo<MultiSelectOption[]>(() => {
    const counts = new Map<string, number>();
    for (const row of rows)
      counts.set(row.kind, (counts.get(row.kind) ?? 0) + 1);
    return Array.from(counts.entries())
      .sort((a, b) => kindLabel(a[0]).localeCompare(kindLabel(b[0])))
      .map(([kind, count]) => ({
        value: kind,
        label: kindLabel(kind),
        count,
      }));
  }, [rows]);

  const visibleRows = useMemo(() => {
    const searchText = search.trim().toLowerCase();
    const filtered = rows.filter((row) => {
      if (selectedKinds.length > 0 && !selectedKinds.includes(row.kind)) {
        return false;
      }
      if (!searchText) return true;
      return [
        row.name,
        kindLabel(row.kind),
        row.project_name ?? "",
        row.project_id ?? "",
        row.asset_id,
      ]
        .join(" ")
        .toLowerCase()
        .includes(searchText);
    });
    return [...filtered].sort((a, b) =>
      compareRows(a, b, sort.key, sort.direction),
    );
  }, [rows, search, selectedKinds, sort]);

  const visibleKeys = useMemo(() => visibleRows.map(rowKey), [visibleRows]);
  const selectedRows = useMemo(
    () => visibleRows.filter((row) => selected.has(rowKey(row))),
    [selected, visibleRows],
  );
  const allSelected =
    visibleKeys.length > 0 && visibleKeys.every((key) => selected.has(key));
  const indeterminate =
    selectedRows.length > 0 && selectedRows.length < visibleKeys.length;

  const columns = useMemo<DataTableColumn<ArchivedRow>[]>(
    () => [
      {
        key: "kind",
        header: defineSourceText("Kind"),
        sortable: true,
        cell: (row) => <KindBadge kind={row.kind} />,
      },
      {
        key: "name",
        header: defineSourceText("Name"),
        sortable: true,
        cell: (row) => (
          <div className="min-w-0">
            <div className="truncate font-medium" title={row.name}>
              {row.name}
            </div>
            <div className="font-mono text-caption text-muted-foreground">
              {row.asset_id.slice(0, 8)}
            </div>
          </div>
        ),
      },
      {
        key: "archived_at",
        header: defineSourceText("Archived"),
        sortable: true,
        cell: (row) => (
          <span
            className="text-muted-foreground"
            title={formatDateTime(row.archived_at)}
          >
            {formatRelativeAge(row.archived_at)}
          </span>
        ),
      },
      {
        key: "project_name",
        header: defineSourceText("Project"),
        sortable: true,
        cell: (row) => (
          <div className="min-w-0">
            <div className="truncate">
              {row.project_name ?? (
                <span className="text-muted-foreground">
                  {i18nT("Unknown project")}
                </span>
              )}
            </div>
            {row.project_id && (
              <div className="font-mono text-caption text-muted-foreground">
                {row.project_id.slice(0, 8)}
              </div>
            )}
          </div>
        ),
      },
      {
        key: "versions",
        header: defineSourceText("Versions"),
        cell: (row) =>
          row.versions_url ? (
            <Link
              to={row.versions_url.replace(/^\/api/, "")}
              className="text-muted-foreground underline"
            >
              {i18nT("History")}
            </Link>
          ) : (
            <span className="text-muted-foreground">—</span>
          ),
      },
    ],
    [i18nT],
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 px-2 pb-2 pt-2">
        <IconArchive size={18} className="text-muted-foreground" />
        <h1 className="text-lg font-semibold">{i18nT("Asset restore")}</h1>
        <div className="ml-auto flex items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            onClick={load}
            disabled={loading}
            aria-label={i18nT("Refresh")}
          >
            <IconRefresh size={14} className={loading ? "animate-spin" : ""} />
          </Button>
        </div>
      </div>
      <Separator />

      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-muted/20 px-3 py-2 text-xs">
        <div className="w-56">
          <MultiSelectPopover
            options={kindOptions}
            selected={selectedKinds}
            onChange={setSelectedKinds}
            allLabel={defineSourceText("All asset types")}
            searchPlaceholder={defineSourceText("Search asset types...")}
            ariaLabel={defineSourceText("Filter by asset type")}
          />
        </div>
        {selectedRows.length > 0 && (
          <div className="ml-auto flex items-center gap-2">
            {i18nRich("<tag0> {value0} selected</tag0>", {
              value0: selectedRows.length,
              tag0: (chunks) => (
                <span className="text-foreground">{chunks}</span>
              ),
            })}
            <Button
              size="sm"
              variant="outline"
              disabled={busyKeys.size > 0}
              onClick={() => setSelected(new Set(visibleKeys))}
            >
              {i18nT("Select visible")}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={busyKeys.size > 0}
              onClick={() => setSelected(new Set())}
            >
              {i18nT("Clear")}
            </Button>
            <Button
              size="sm"
              disabled={busyKeys.size > 0}
              onClick={() => restoreRows(selectedRows)}
            >
              <IconRestore className="mr-1 h-3.5 w-3.5" />
              {i18nT("Restore {value0}", { value0: selectedRows.length })}
            </Button>
          </div>
        )}
        {selectedRows.length === 0 && (
          <span className="ml-auto text-muted-foreground">
            {i18nT(
              "{count, plural, one {# archived asset} other {# archived assets}}",
              { count: visibleRows.length },
            )}
          </span>
        )}
      </div>

      {error && (
        <p className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </p>
      )}
      {restoreMessage && (
        <p className="m-3 rounded border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-sm">
          {restoreMessage}
        </p>
      )}

      {truncated && (
        <p className="mx-3 mt-3 rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-muted-foreground">
          {i18nT(
            "Showing the most recently archived 200 entries. Narrow by search or asset type when older archives are not visible.",
          )}
        </p>
      )}

      <div className="min-h-0 flex-1 p-3">
        <div className="h-full overflow-hidden rounded border border-border">
          <DataTable
            columns={columns}
            rows={visibleRows}
            rowKey={rowKey}
            loading={loading}
            emptyState={
              rows.length === 0
                ? "No archived assets. When operators or users archive an asset, it appears here for restore."
                : "No archived assets match the current filters."
            }
            search={{
              value: search,
              onChange: setSearch,
              placeholder: i18nT("Search archived assets..."),
            }}
            sort={{
              value: sort,
              onChange: (next) => setSort(next as typeof sort),
            }}
            selection={{
              selectedKeys: selected,
              allSelected,
              indeterminate,
              onToggleAll: () => {
                setSelected((prev) => {
                  if (allSelected) {
                    const next = new Set(prev);
                    for (const key of visibleKeys) next.delete(key);
                    return next;
                  }
                  return new Set([...prev, ...visibleKeys]);
                });
              },
              onToggleRow: (row) => {
                const key = rowKey(row);
                setSelected((prev) => {
                  const next = new Set(prev);
                  if (next.has(key)) next.delete(key);
                  else next.add(key);
                  return next;
                });
              },
              rowLabel: (row) => row.name,
            }}
            rowActions={(row) => (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => restoreRows([row])}
                disabled={busyKeys.has(rowKey(row))}
              >
                {busyKeys.has(rowKey(row)) ? (
                  <IconLoader2 size={14} className="animate-spin" />
                ) : (
                  <>
                    <IconRestore size={14} className="mr-1" />
                    {i18nT("Restore")}
                  </>
                )}
              </Button>
            )}
          />
        </div>
      </div>
    </div>
  );
}

function rowKey(row: ArchivedRow): string {
  return `${row.kind}:${row.asset_id}`;
}

function KindBadge({ kind }: { kind: string }) {
  const { t: i18nT } = useI18n();
  const meta = getAssetKindMeta(kind);
  const Icon = meta.Icon;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption ${meta.badgeClass}`}
    >
      <Icon className="h-3 w-3" />
      {i18nT(meta.displayName)}
    </span>
  );
}

function compareRows(
  a: ArchivedRow,
  b: ArchivedRow,
  key: SortKey,
  direction: DataTableSortDirection,
): number {
  const dir = direction === "asc" ? 1 : -1;
  if (key === "archived_at") {
    return (
      (new Date(a.archived_at).getTime() - new Date(b.archived_at).getTime()) *
      dir
    );
  }
  const left = valueForSort(a, key);
  const right = valueForSort(b, key);
  return left.localeCompare(right) * dir;
}

function valueForSort(row: ArchivedRow, key: Exclude<SortKey, "archived_at">) {
  if (key === "kind") return kindLabel(row.kind);
  if (key === "project_name") return row.project_name ?? row.project_id ?? "";
  return row.name;
}
