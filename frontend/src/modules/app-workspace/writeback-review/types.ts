/** The write-back review the app workspace, publish and external-app reads
 * return: each original source, the fields an app edits that come from it,
 * and whether those edits reach it. Mirrors `WritebackReview` on the server. */

export type WritebackFix =
  "allow_edits" | "reconnect" | "pick_column" | "review";

export interface WritebackProblem {
  fix: WritebackFix;
  reason: string;
  /** The connection permission `allow_edits` requests. */
  action?: string | null;
  /** The login to change for `allow_edits` and `reconnect`. */
  account_id?: string | null;
}

export interface WritebackTarget {
  datatable_id: string;
  /** Where the column is, in the source's own words: a sheet tab or a table. */
  place: string;
  column: string;
  column_label: string;
}

/** `blocked`: writes back once its problems are fixed; `read_only`: never
 * editable in Lodge (a computed value, a past event, a field the source fixes). */
export type WritebackFieldStatus = "writes" | "blocked" | "read_only";

export interface WritebackField {
  key: string;
  mapping_id: string;
  property: string;
  label: string;
  entity_label: string;
  status: WritebackFieldStatus;
  /** Blocked only by a permission, a reconnect or a column to pick: edits are saved
   * and queued until then. Any other block refuses edits meanwhile. */
  queued?: boolean;
  problems: WritebackProblem[];
  /** Why a read-only field can't be edited in Lodge. */
  note?: string | null;
  targets: WritebackTarget[];
}

export interface WritebackSource {
  key: string;
  /** A connector type; empty for a source Lodge can no longer see. */
  kind: string;
  name: string;
  url?: string | null;
  connection_id?: string | null;
  fields: WritebackField[];
  /** Edits saved in Lodge and queued until Lodge may edit this source. */
  waiting_edits?: number;
}

/** An action the app runs that sends something to another app, such as a comment. */
export interface WritebackSend {
  operation: string;
  label: string;
  kind: string;
  connection_name: string;
  /** The permission it uses, such as `asana.Story.create`. */
  action: string;
  /** Why it cannot be sent yet. */
  problem?: string | null;
}

export interface WritebackReview {
  /** `project` when Lodge could not tell which fields the app edits. */
  scope: "app" | "project" | "restricted";
  can_configure: boolean;
  sources: WritebackSource[];
  sends?: WritebackSend[];
}

/** Re-reads the review after a fix; `null` when the caller can no longer see it. */
export type ReloadReview = () => Promise<WritebackReview | null | undefined>;
