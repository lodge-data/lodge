import type { TransformInput } from "./api";
import { defineSourceText } from "@/lib/i18n";

export type DraftInputKind = "datatable" | "document_query" | "other";

export interface DraftInput {
  key: string;
  kind: DraftInputKind;
  name: string;
  datatableId: string;
  connectorId: string;
  processingStatus: string;
  limit: string;
  original: TransformInput | null;
}

export function inputToDraft(input: TransformInput): DraftInput {
  if (
    input.kind === "document" &&
    (input.mode === "query" || input.where || input.query)
  ) {
    const where = input.where ?? input.query ?? {};
    const connectorId =
      typeof where.connector_id === "string"
        ? where.connector_id
        : typeof where.connector_config_id === "string"
          ? where.connector_config_id
          : "";
    return {
      key: crypto.randomUUID(),
      kind: "document_query",
      name: input.name ?? defineSourceText("documents"),
      datatableId: "",
      connectorId,
      processingStatus:
        typeof where.processing_status === "string"
          ? where.processing_status
          : "complete",
      limit: typeof input.limit === "number" ? String(input.limit) : "",
      original: input,
    };
  }
  if (input.kind === "datatable") {
    return {
      key: crypto.randomUUID(),
      kind: "datatable",
      name: input.name ?? defineSourceText("input_table"),
      datatableId: input.id ?? "",
      connectorId: "",
      processingStatus: "",
      limit: "",
      original: input,
    };
  }
  return {
    key: crypto.randomUUID(),
    kind: "other",
    name: input.name ?? input.kind,
    datatableId: "",
    connectorId: "",
    processingStatus: "",
    limit: "",
    original: input,
  };
}

export function draftsToInputs(drafts: DraftInput[]): TransformInput[] {
  return drafts.map((draft) => {
    const name = draft.name.trim();
    if (draft.kind === "document_query") {
      const where: Record<string, unknown> = {};
      if (draft.connectorId) where.connector_id = draft.connectorId;
      if (draft.processingStatus)
        where.processing_status = draft.processingStatus;
      const input: TransformInput = {
        kind: "document",
        mode: "query",
        name: name || defineSourceText("documents"),
        where,
      };
      const limit = parseInt(draft.limit, 10);
      if (Number.isFinite(limit) && limit > 0) input.limit = limit;
      return input;
    }
    if (draft.kind === "datatable") {
      return {
        kind: "datatable",
        id: draft.datatableId,
        name: name || defineSourceText("input_table"),
      };
    }
    return {
      ...(draft.original ?? { kind: "datatable", id: "" }),
      name: name || draft.original?.name,
    };
  });
}

export function nextAvailableName(current: DraftInput[], base: string) {
  const names = new Set(current.map((input) => input.name));
  if (!names.has(base)) return base;
  let index = 2;
  while (names.has(`${base}_${index}`)) index += 1;
  return `${base}_${index}`;
}
