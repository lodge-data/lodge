import {
  createSpreadsheetWorkspace,
  listSpreadsheetWorkspaces,
} from "@/modules/spreadsheet/api";

export async function openSpreadsheetWorkspaceForDocument(args: {
  projectId: string;
  documentId: string;
  documentTitle: string;
}): Promise<string> {
  const existing = await listSpreadsheetWorkspaces(
    args.projectId,
    false,
    undefined,
    args.documentId,
  );
  const bound = existing.find(
    (ws) =>
      ws.data_source_kind === "document" &&
      ws.source_document_id === args.documentId &&
      ws.archived_at === null,
  );
  const target =
    bound ??
    (await createSpreadsheetWorkspace({
      project_id: args.projectId,
      name: args.documentTitle,
      data_source_kind: "document",
      source_document_id: args.documentId,
    }));
  return `/projects/${args.projectId}/workspaces/spreadsheet/${target.id}/standalone`;
}
