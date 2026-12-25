import type { WritebackField, WritebackReview, WritebackSource } from "./types";

/** A field of the review, blocked on the Sheets edit permission unless overridden. */
export function reviewField(
  overrides: Partial<WritebackField> = {},
): WritebackField {
  return {
    key: "mapping-1:stage",
    mapping_id: "mapping-1",
    property: "stage",
    label: "Stage",
    entity_label: "Athlete",
    status: "blocked",
    queued: true,
    problems: [
      {
        fix: "allow_edits",
        reason: "Lodge can read this sheet but not edit it.",
        action: "google_drive.Row.update",
        account_id: "account-1",
      },
    ],
    note: null,
    targets: [
      {
        datatable_id: "table-1",
        place: "Roster",
        column: "stage",
        column_label: "Stage",
      },
    ],
    ...overrides,
  };
}

export function reviewSource(
  fields: WritebackField[],
  overrides: Partial<WritebackSource> = {},
): WritebackSource {
  return {
    key: "google_sheet:file-1",
    kind: "google_drive",
    name: "Client roster",
    url: "https://docs.google.com/spreadsheets/d/file-1/edit",
    connection_id: "connection-1",
    fields,
    ...overrides,
  };
}

/** One sheet whose one field waits only on the Sheets edit permission. */
export const BLOCKED_REVIEW: WritebackReview = {
  scope: "app",
  can_configure: true,
  sources: [reviewSource([reviewField()])],
};
