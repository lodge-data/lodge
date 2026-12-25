/**
 * Typed wrappers for the DataTable branches + checkouts endpoints.
 *
 * Three groups of endpoints back the version-control sidebar:
 *
 *  - ``/tables/{id}/branches/...`` — list/create/patch/
 *    archive/unarchive
 *  - ``/tables/{id}/checkout`` — get/put/delete the calling
 *    user's branch pin
 *  - ``/tables/{id}/transactions`` — list of commits, used
 *    for the time-travel pin
 */

import { apiFetch } from "@/api/client";

export interface DataTableBranchRead {
  id: string;
  datatable_id: string;
  name: string;
  description: string | null;
  head_transaction_id: string | null;
  is_default: boolean;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DataTableBranchCreateBody {
  name: string;
  description?: string;
  from_transaction_id?: string;
}

export interface DataTableBranchUpdateBody {
  name?: string;
  description?: string;
}

export interface DataTableCheckoutRead {
  id: string | null;
  datatable_id: string;
  user_id: string | null;
  branch_id: string;
  branch_name: string;
  transaction_id: string | null;
  status: "clean" | "dirty" | "detached";
  synthetic: boolean;
}

export interface DataTableCheckoutSetBody {
  branch_id: string;
  transaction_id?: string;
}

export interface DataTableTransactionRead {
  id: string;
  datatable_id: string;
  parent_transaction_id: string | null;
  transaction_type: "snapshot" | "append" | "upsert";
  row_count: number | null;
  effective_row_count: number | null;
  is_current: boolean;
  committed_at: string;
  committed_by: string | null;
  schema_snapshot: { name: string; type: string }[];
  message: string | null;
}

export interface DataTableRestoreRunRead {
  id: string;
  project_id: string;
  datatable_id: string;
  source_transaction_id: string;
  restored_transaction_id: string | null;
  status:
    "queued" | "running" | "cancelling" | "succeeded" | "failed" | "cancelled";
  progress: { phase?: string; percent?: number; rows?: number };
  error_text: string | null;
  cancel_requested: boolean;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------
// Branches
// ---------------------------------------------------------------------------

export async function listTableBranches(
  tableId: string,
  opts: { includeArchived?: boolean } = {},
): Promise<DataTableBranchRead[]> {
  const qs = opts.includeArchived ? "?include_archived=true" : "";
  return apiFetch<DataTableBranchRead[]>(`/tables/${tableId}/branches${qs}`);
}

export async function createTableBranch(
  tableId: string,
  body: DataTableBranchCreateBody,
): Promise<DataTableBranchRead> {
  return apiFetch<DataTableBranchRead>(`/tables/${tableId}/branches`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function archiveTableBranch(
  tableId: string,
  branchId: string,
): Promise<void> {
  await apiFetch<void>(`/tables/${tableId}/branches/${branchId}`, {
    method: "DELETE",
  });
}

export async function unarchiveTableBranch(
  tableId: string,
  branchId: string,
): Promise<DataTableBranchRead> {
  return apiFetch<DataTableBranchRead>(
    `/tables/${tableId}/branches/${branchId}/unarchive`,
    { method: "POST" },
  );
}

// ---------------------------------------------------------------------------
// Checkout
// ---------------------------------------------------------------------------

export async function getTableCheckout(
  tableId: string,
): Promise<DataTableCheckoutRead> {
  return apiFetch<DataTableCheckoutRead>(`/tables/${tableId}/checkout`);
}

export async function setTableCheckout(
  tableId: string,
  body: DataTableCheckoutSetBody,
): Promise<DataTableCheckoutRead> {
  return apiFetch<DataTableCheckoutRead>(`/tables/${tableId}/checkout`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

export async function clearTableCheckout(tableId: string): Promise<void> {
  await apiFetch<void>(`/tables/${tableId}/checkout`, { method: "DELETE" });
}

// ---------------------------------------------------------------------------
// Transactions (recent history for time-travel)
// ---------------------------------------------------------------------------

export async function listTableTransactions(
  tableId: string,
  opts: { limit?: number; offset?: number } = {},
): Promise<DataTableTransactionRead[]> {
  const params = new URLSearchParams();
  if (opts.limit !== undefined) params.set("limit", String(opts.limit));
  if (opts.offset !== undefined) params.set("offset", String(opts.offset));
  const qs = params.toString();
  return apiFetch<DataTableTransactionRead[]>(
    `/tables/${tableId}/transactions${qs ? `?${qs}` : ""}`,
  );
}

export async function listTableRestoreRuns(
  tableId: string,
): Promise<DataTableRestoreRunRead[]> {
  return apiFetch<DataTableRestoreRunRead[]>(`/tables/${tableId}/restore-runs`);
}

export async function restoreTableTransaction(
  tableId: string,
  transactionId: string,
): Promise<DataTableRestoreRunRead> {
  return apiFetch<DataTableRestoreRunRead>(
    `/tables/${tableId}/transactions/${transactionId}/restore`,
    { method: "POST" },
  );
}

export async function cancelTableRestore(
  tableId: string,
  runId: string,
): Promise<DataTableRestoreRunRead> {
  return apiFetch<DataTableRestoreRunRead>(
    `/tables/${tableId}/restore-runs/${runId}/cancel`,
    { method: "POST" },
  );
}
