import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { ApiRequestError } from "@/api/response";

/** One page of a table's own rows, as served by the read-only
 * `/tables/{id}/preview` endpoint. */
export interface TableRowsPreviewPage {
  columns: string[];
  rows: Record<string, unknown>[];
  total_rows: number;
  offset: number;
  has_more: boolean;
}

export type TableRowsPreviewState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "denied" }
  | { status: "ready"; page: TableRowsPreviewPage };

/** Fetches one page of a table's rows through the same read-only preview
 * endpoint the spreadsheet workspace hydrates from -- so every caller
 * inherits that endpoint's read authorization, row-level security,
 * markings/redaction, and ambient branch scope instead of adding a second
 * code path.
 *
 * Pass `asOfTransaction` to read a specific historical commit (used by the
 * "preview this version" action) WITHOUT touching the caller's branch
 * checkout -- the checkout is a separate, explicitly-opted-into pin, and a
 * preview must never move it as a side effect of merely looking. */
export function useTableRowsPreview({
  tableId,
  projectId,
  limit,
  offset,
  asOfTransaction,
  enabled = true,
}: {
  tableId: string;
  projectId?: string;
  limit: number;
  offset: number;
  asOfTransaction?: string;
  /** Skip fetching entirely, e.g. while a dialog that owns this hook is
   * closed. Defaults to true so existing callers are unaffected. */
  enabled?: boolean;
}): TableRowsPreviewState {
  const [state, setState] = useState<TableRowsPreviewState>({
    status: "loading",
  });

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const aborter = new AbortController();
    setState({ status: "loading" });
    const params = new URLSearchParams({
      limit: String(limit),
      offset: String(offset),
    });
    if (projectId) params.set("project_id", projectId);
    if (asOfTransaction) params.set("as_of_transaction", asOfTransaction);
    apiFetch<TableRowsPreviewPage>(`/tables/${tableId}/preview?${params}`, {
      signal: aborter.signal,
    })
      .then((page) => {
        if (!cancelled) setState({ status: "ready", page });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiRequestError && err.status === 403) {
          setState({ status: "denied" });
        } else {
          setState({
            status: "error",
            message:
              err instanceof Error ? err.message : String(err ?? "unknown"),
          });
        }
      });
    return () => {
      cancelled = true;
      aborter.abort();
    };
  }, [tableId, projectId, limit, offset, asOfTransaction, enabled]);

  return state;
}
