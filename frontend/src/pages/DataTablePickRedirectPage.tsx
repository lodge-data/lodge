import { useEffect, useRef, useState } from "react";
import {
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { IconLoader2 } from "@tabler/icons-react";
import { ErrorView } from "@/modules/asset-info/AssetInfoLayout";
import { openWorkspaceForDataTable } from "@/lib/openWorkspaceForDataTable";
import {
  createSpreadsheetWorkspace,
  listSpreadsheetWorkspaces,
} from "@/modules/spreadsheet/api";
import { apiFetch } from "@/api/client";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { useLocatorTarget } from "@/modules/lineage/useLocatorTarget";
import { SourceTableView } from "@/modules/spreadsheet/SourceTableView";

interface DataTableRead {
  id: string;
  display_name: string;
}

/** Redirector for datatable pick mode.
 *
 * Datatables have no inherent editable surface -- the rows live in
 * whatever workspace is bound to them (spreadsheet, analysis, etc.).
 * Pick mode on a datatable opens (or finds) a spreadsheet workspace
 * bound to this table, then forwards the cite-pick params with a
 * ``cite-target=<tableId>`` + ``cite-target-kind=datatable`` override
 * so ``SpreadsheetWorkspace``'s pick handler emits ``{row_ids: [...]}``
 * locators against the *datatable* rather than the spreadsheet.
 *
 * The "find-or-create" semantics match what the "Open in spreadsheet"
 * button does on the datatable info page, so the user gets the same
 * workspace whether they enter via the info page or via citation
 * pick mode -- no orphaned single-use workspaces.
 */
function DataTableSpreadsheetRedirectPage({ mode }: { mode: "pick" | "open" }) {
  const { t: i18nT } = useI18n();
  const { projectId, assetId: datatableId } = useParams<{
    projectId: string;
    assetId: string;
  }>();
  const [search] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  // React StrictMode runs effects through a setup/cleanup/setup cycle in
  // development. Keep one in-flight find-or-create request per URL, but
  // attach a fresh completion handler on each setup so the redirect still
  // completes after the first cleanup.
  const requestKeyRef = useRef<string | null>(null);
  const openPromiseRef = useRef<Promise<string | null> | null>(null);

  useEffect(() => {
    if (!projectId || !datatableId) return;
    const requestKey = `${projectId}:${datatableId}`;
    if (requestKeyRef.current !== requestKey) {
      requestKeyRef.current = requestKey;
      openPromiseRef.current = (async () => {
        // Fetch the datatable's display name so the auto-minted
        // spreadsheet (if we have to create one) inherits a useful
        // label.
        const [table, workspaces] = await Promise.all([
          apiFetch<DataTableRead>(`/tables/${datatableId}`),
          listSpreadsheetWorkspaces(projectId),
        ]);
        return openWorkspaceForDataTable({
          projectId,
          datatableId,
          datatableName: table.display_name,
          list: async () => workspaces,
          create: createSpreadsheetWorkspace,
          standaloneRoute: (pid, wid) =>
            `/projects/${pid}/workspaces/spreadsheet/${wid}/standalone`,
        });
      })();
    }
    const openPromise = openPromiseRef.current;
    if (openPromise === null) return;
    let cancelled = false;
    (async () => {
      try {
        const route = await openPromise;
        if (cancelled) return;
        if (route === null) {
          // Viewing as someone, with no spreadsheet to show: the table's own
          // page shows its rows without creating anything.
          navigate(
            `/projects/${projectId}/tables/${datatableId}${location.search}${location.hash}`,
            { replace: true },
          );
        } else if (mode === "pick") {
          // Forward pick params unchanged and append the cite-target
          // override so the spreadsheet's pick UI knows it's picking
          // rows for the datatable, not cells for the spreadsheet.
          const params = new URLSearchParams(search);
          params.set("cite-target", datatableId);
          params.set("cite-target-kind", "datatable");
          navigate(`${route}?${params.toString()}`, { replace: true });
        } else {
          // Opening a datatable locator uses the same bound
          // spreadsheet surface, but preserves the locator hash
          // (``#rows=...``) so the spreadsheet can highlight it.
          navigate(`${route}${location.search}${location.hash}`, {
            replace: true,
          });
        }
      } catch (err) {
        if (!cancelled) {
          openPromiseRef.current = null;
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText(
                  "Failed to open a spreadsheet view of this table",
                ),
          );
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [
    projectId,
    datatableId,
    search,
    location.search,
    location.hash,
    mode,
    navigate,
  ]);

  if (!projectId || !datatableId) {
    return <ErrorView message={defineSourceText("Missing URL params")} />;
  }
  if (error) return <ErrorView message={error} />;
  return (
    <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
      <IconLoader2 className="h-4 w-4 animate-spin" />
      {mode === "pick"
        ? i18nT("Opening a spreadsheet view to pick rows...")
        : i18nT("Opening a spreadsheet view...")}
    </div>
  );
}

export function DataTablePickRedirectPage() {
  return <DataTableSpreadsheetRedirectPage mode="pick" />;
}

export function DataTableOpenRedirectPage() {
  const { assetId } = useParams<{ assetId: string }>();
  const locator = useLocatorTarget("datatable");
  const cell = locator?.cell as { row_key?: unknown } | undefined;
  if (assetId && locator && (typeof locator.row_key === "string" || typeof cell?.row_key === "string")) {
    return <SourceTableView tableId={assetId} locator={locator} />;
  }
  return <DataTableSpreadsheetRedirectPage mode="open" />;
}
