import {
  IconCheck,
  IconDatabase,
  IconKey,
  IconLoader2,
  IconRefresh,
  IconSettings,
  IconX,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { formatBytes } from "@/lib/format";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { ActionTooltip } from "./UserManagementComponents";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

interface StorageFootprintRow {
  project_id: string;
  project_name: string | null;
  document_count: number;
  document_chunks: number;
  datatable_count: number;
  datatable_rows: number;
  datatable_bytes: number;
  document_workspace_bytes: number;
  document_attachment_bytes: number;
  known_bytes: number;
}

interface StorageFootprintResponse {
  rows: StorageFootprintRow[];
  /** Deployment-level facts: null for a tenant caller, set for a system admin. */
  object_storage_backend: string | null;
  object_storage_encryption_configured: boolean | null;
}

/** Storage footprint report.
 *
 * Per-project view of logical volume plus exact tracked bytes. Source
 * documents still expose chunk counts until original blob sizes are
 * persisted on Document rows. */
export function AdminStorage() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [rows, setRows] = useState<StorageFootprintRow[]>([]);
  const { canOpen } = useAdminCan();
  const [storageBackend, setStorageBackend] = useState<string | null>(null);
  const [encryptionConfigured, setEncryptionConfigured] = useState<
    boolean | null
  >(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<StorageFootprintResponse>(
        "/admin/storage-footprint",
      );
      setRows(data.rows);
      setStorageBackend(data.object_storage_backend ?? null);
      setEncryptionConfigured(
        data.object_storage_encryption_configured ?? null,
      );
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load footprint"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const totals = rows.reduce(
    (acc, r) => ({
      document_count: acc.document_count + r.document_count,
      document_chunks: acc.document_chunks + r.document_chunks,
      datatable_count: acc.datatable_count + r.datatable_count,
      datatable_rows: acc.datatable_rows + r.datatable_rows,
      known_bytes: acc.known_bytes + r.known_bytes,
    }),
    {
      document_count: 0,
      document_chunks: 0,
      datatable_count: 0,
      datatable_rows: 0,
      known_bytes: 0,
    },
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconDatabase className="text-muted-foreground h-5 w-5" />
          <h1 className="text-foreground text-lg font-semibold">
            {i18nT("Storage Footprint")}
          </h1>
        </div>
        <ActionTooltip label={defineSourceText("Refresh storage footprint")}>
          <Button
            size="icon"
            variant="outline"
            onClick={load}
            disabled={loading}
            aria-label={i18nT("Refresh storage footprint")}
          >
            <IconRefresh
              className={`h-4 w-4 ${loading ? "animate-spin" : ""}`}
            />
          </Button>
        </ActionTooltip>
      </div>
      <Separator />

      {error && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive m-3 rounded border px-3 py-2 text-xs">
          {error}
        </div>
      )}

      {storageBackend !== null && encryptionConfigured !== null && (
        <div className="border-border bg-muted/20 grid gap-3 border-b p-3 lg:grid-cols-[minmax(0,1fr)_auto]">
          <div>
            <div className="text-muted-foreground text-xs font-semibold uppercase tracking-wide">
              {i18nT("Storage answer")}
            </div>
            <div className="text-foreground mt-1 text-xl font-semibold">
              {encryptionConfigured
                ? i18nT("Object storage encryption is configured")
                : i18nT("Object storage encryption needs setup")}
            </div>
            <p className="text-muted-foreground mt-1 max-w-3xl text-sm">
              {i18nT(
                "Lodge stores document blobs, workspace attachments, templates, and table archives in the configured object store. The byte report below shows usage; encryption posture is the control used by the compliance evidence packet.",
              )}
            </p>
          </div>
          <div className="grid min-w-80 grid-cols-2 gap-2 text-xs">
            <PostureTile
              label={defineSourceText("Backend")}
              value={storageBackend}
              icon={IconDatabase}
            />
            <PostureTile
              label={defineSourceText("Encryption")}
              value={
                encryptionConfigured
                  ? defineSourceText("Configured")
                  : defineSourceText("Not configured")
              }
              icon={encryptionConfigured ? IconCheck : IconX}
              tone={encryptionConfigured ? "good" : "bad"}
            />
            {canOpen("/admin/config") && (
              <Button
                asChild
                size="sm"
                variant="outline"
                className="col-span-2"
              >
                <Link to="/admin/config">
                  <IconSettings className="mr-1 h-3.5 w-3.5" />
                  {i18nRich("Configure object storage")}
                </Link>
              </Button>
            )}
          </div>
        </div>
      )}

      <div className="border-border bg-muted/10 grid grid-cols-2 gap-3 border-b px-3 py-2 text-xs sm:grid-cols-5">
        <TotalTile
          label={defineSourceText("Known bytes")}
          value={formatBytes(totals.known_bytes)}
        />
        <TotalTile
          label={defineSourceText("Documents")}
          value={totals.document_count.toLocaleString(getActiveLocale())}
        />
        <TotalTile
          label={defineSourceText("Doc chunks")}
          value={totals.document_chunks.toLocaleString(getActiveLocale())}
        />
        <TotalTile
          label={defineSourceText("Tables")}
          value={totals.datatable_count.toLocaleString(getActiveLocale())}
        />
        <TotalTile
          label={defineSourceText("Table rows")}
          value={totals.datatable_rows.toLocaleString(getActiveLocale())}
        />
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {loading && rows.length === 0 ? (
          <div className="text-muted-foreground flex items-center gap-2 p-8 text-sm">
            <IconLoader2 className="h-4 w-4 animate-spin" />
            {i18nRich("Loading…")}
          </div>
        ) : rows.length === 0 ? (
          <div className="border-border text-muted-foreground rounded border border-dashed p-8 text-center text-sm">
            {i18nT("No documents or datatables in any project yet.")}
          </div>
        ) : (
          <div className="border-border overflow-hidden rounded border">
            <table className="w-full text-xs" data-testid="storage-table">
              <thead className="bg-muted/30">
                <tr>
                  <th className="text-muted-foreground px-3 py-2 text-left font-semibold">
                    {i18nT("Project")}
                  </th>
                  <th className="text-muted-foreground px-3 py-2 text-right font-semibold">
                    {i18nT("Known bytes")}
                  </th>
                  <th className="text-muted-foreground px-3 py-2 text-right font-semibold">
                    {i18nT("Documents")}
                  </th>
                  <th className="text-muted-foreground px-3 py-2 text-right font-semibold">
                    {i18nT("Doc chunks")}
                  </th>
                  <th className="text-muted-foreground px-3 py-2 text-right font-semibold">
                    {i18nT("Tables")}
                  </th>
                  <th className="text-muted-foreground px-3 py-2 text-right font-semibold">
                    {i18nT("Table rows")}
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <StorageRow key={r.project_id} row={r} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function PostureTile({
  label,
  value,
  icon: Icon,
}: {
  label: string;
  value: string;
  icon: typeof IconKey;
  tone?: "good" | "bad";
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="flex items-center gap-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
        <Icon className="h-3 w-3" />
        {label}
      </div>
      <div className="mt-0.5 truncate text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
    </div>
  );
}

function TotalTile({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5 text-foreground">
        {value}
      </div>
    </div>
  );
}

function StorageRow({ row }: { row: StorageFootprintRow }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <tr
      className="border-border hover:bg-surface-hover border-t"
      data-testid={`storage-row-${row.project_id}`}
    >
      <td className="px-3 py-2">
        <span className="text-foreground font-medium">
          {row.project_name ?? (
            <span className="text-muted-foreground italic">
              {i18nT("unknown")}
            </span>
          )}
        </span>
        <div className="text-muted-foreground font-mono text-caption">
          {row.project_id.slice(0, 8)}
        </div>
      </td>
      <td className="px-3 py-2 text-right">
        <div className="text-foreground font-mono">
          {formatBytes(row.known_bytes)}
        </div>
        <div className="text-muted-foreground text-caption">
          {i18nRich("Tables {value0} · Workspaces {value1}", {
            value0: formatBytes(row.datatable_bytes),
            value1: formatBytes(
              row.document_workspace_bytes + row.document_attachment_bytes,
            ),
          })}
        </div>
      </td>
      <td className="text-foreground px-3 py-2 text-right font-mono">
        {row.document_count.toLocaleString(getActiveLocale())}
      </td>
      <td className="text-foreground px-3 py-2 text-right font-mono">
        {row.document_chunks.toLocaleString(getActiveLocale())}
      </td>
      <td className="text-foreground px-3 py-2 text-right font-mono">
        {row.datatable_count.toLocaleString(getActiveLocale())}
      </td>
      <td className="text-foreground px-3 py-2 text-right font-mono">
        {row.datatable_rows.toLocaleString(getActiveLocale())}
      </td>
    </tr>
  );
}
