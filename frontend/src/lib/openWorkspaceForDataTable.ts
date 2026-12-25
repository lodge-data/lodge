/**
 * Shared "Open in <workspace kind>" helper.
 *
 * Both ``Open in spreadsheet`` and ``Open in analysis`` on the
 * DataTable info page do the same thing: list project workspaces of
 * a given kind, find the one bound to this DataTable (same project,
 * same data_source_id, not archived), or mint one — then navigate
 * to its standalone route. While viewing as someone nothing is
 * minted: with no bound workspace it resolves ``null``. Lifting the
 * dance into a helper means a future "Open in <X>" button is two extra
 * type-safe lines, not another copy-paste of the de-dup-or-create
 * contract.
 */

import { getViewAs } from "@/api/viewAs";

interface BindableWorkspaceRow {
  id: string;
  data_source_kind: string;
  data_source_id: string | null;
  archived_at: string | null;
}

interface CreateBoundBody {
  project_id: string;
  name: string;
  data_source_kind: "datatable";
  data_source_id: string;
}

export async function openWorkspaceForDataTable<
  Row extends BindableWorkspaceRow,
>(args: {
  projectId: string;
  datatableId: string;
  datatableName: string;
  list: (projectId: string) => Promise<Row[]>;
  create: (body: CreateBoundBody) => Promise<Row>;
  standaloneRoute: (projectId: string, workspaceId: string) => string;
}): Promise<string | null> {
  const existing = await args.list(args.projectId);
  const bound = existing.find(
    (ws) =>
      ws.data_source_kind === "datatable" &&
      ws.data_source_id === args.datatableId &&
      ws.archived_at === null,
  );
  if (!bound && getViewAs()) return null;
  const target =
    bound ??
    (await args.create({
      project_id: args.projectId,
      name: args.datatableName,
      data_source_kind: "datatable",
      data_source_id: args.datatableId,
    }));
  return args.standaloneRoute(args.projectId, target.id);
}
