import {
  accessRequest,
  type AccessContext,
} from "@/modules/admin/dataAccess/api";
import type { Persona } from "./api";

export type Expect = "none" | "some" | "all" | "at_most";

export interface Expectation {
  /** A kind of record, like "entity:invoice". */
  group: string;
  expect: Expect;
  /** Only with "at_most". */
  max?: number;
}

export interface CheckGroup {
  key: string;
  singular: string;
  plural: string;
}

export interface Violation extends Expectation {
  persona_id: string;
  persona: string;
  count: number;
  total: number;
  /** The records that break it: opened when none or at most were expected, missing when all were. */
  records: string[];
}

export interface Drifted {
  persona_id: string;
  persona: string;
  group: string;
  gained: string[];
  lost: string[];
  /** Why the persona now opens, or no longer opens, each record. Absent on checks run before reasons were recorded. */
  reasons?: Record<string, string>;
  /** Per record: what opens it, what the persona holds, and the change that moved it. Absent on checks run before causes were recorded. */
  explanations?: Record<string, DriftExplanation>;
}

/** What kind of recorded change moved a persona's access to a record. */
export type CauseKind =
  | "link_removed"
  | "link_added"
  | "record_removed"
  | "record_added"
  | "requirement_changed"
  | "grant_removed"
  | "grant_added"
  | "value_changed"
  | "rule_edited"
  | "input_confirmed"
  | "persona_edited";

/** The one recorded change that moved access, said as one line. */
export interface DriftCause {
  /** The same id on two records means one change moved both. */
  id: string;
  kind: CauseKind;
  /** When Lodge observed the change. */
  at: string;
  /** The sync, person or "Access rules" that made it, when known. */
  by: string | null;
  text: string;
  /** The synced table and source row the change came from. */
  source: {
    table_id: string;
    table_name: string;
    mapping_name: string;
    run_id: string | null;
    row_key: string | null;
  } | null;
  /** The access rule the change came from. */
  rule: { id: string; name: string | null } | null;
  /** Records whose changes share this key share one cause. */
  group: string;
}

/** One way to open a record, with what kind of way it is for its icon. */
export interface OpenOption {
  kind:
    | "relation"
    | "role"
    | "group"
    | "person"
    | "match"
    | "all"
    | "none"
    | "open"
    | "clearance";
  text: string;
}

/** What one persona holds in a dimension: "manages" Tamsin Marsh, Bastian Crewe. */
export interface HeldRecords {
  verb: string;
  /** The first few, by name; `more` counts the rest. */
  names: string[];
  more: number;
}

/**
 * How the persona's holdings bear on the record: what opens it, what is
 * missing, or a same-named record held instead (`record_id` opens it).
 */
export interface HoldLine {
  kind: "opens" | "miss" | "duplicate";
  text: string;
  record_id: string | null;
}

export interface PersonaHolds {
  held: HeldRecords[];
  lines: HoldLine[];
}

export interface DriftExplanation {
  /** Every group is needed; any one item of a group is enough. */
  /** Checks stored before options had kinds list plain sentences. */
  requires: { dimension: string | null; any_of: (OpenOption | string)[] }[];
  /** What the persona has in the dimensions the record asks for. */
  holds: PersonaHolds;
  /** Null when nothing recorded since `checked_since` explains the move. */
  cause: DriftCause | null;
  checked_since: string;
  /** Set when the window starts before Lodge kept this evidence. */
  recorded_from?: string | null;
}

/** A problem seen once, held until a check minutes later confirms it. */
export type Confirming<T> = T & { first_seen: string };

export interface Explained {
  persona_id: string;
  persona: string;
  group: string;
  gained: number;
  lost: number;
  change_set_id: string;
  change_title: string;
}

/** Ordinary movement in confirmed data, accepted without asking anybody. */
export interface RoutineChange {
  persona_id: string;
  persona: string;
  group: string;
  gained: number;
  lost: number;
  at: string;
  /** The tables whose rows made the change; empty when it was not a sync. */
  sources: string[];
}

export interface CheckResult {
  groups: CheckGroup[];
  personas: {
    id: string;
    name: string;
    opens_project: boolean;
    expectations: Expectation[];
    groups: Record<string, { count: number; total: number }>;
  }[];
  records_on_hold: number;
  violations: Violation[];
  drift: Drifted[];
  explained: Explained[];
  /** Newest first, the last seven days. Absent on checks run before it existed. */
  routine?: RoutineChange[];
  names: Record<string, string>;
  /** Problems seen once and not failing yet. Absent on checks run before confirming existed. */
  confirming?: {
    violations: Confirming<Violation>[];
    drift: Confirming<Drifted>[];
  };
}

/** One fact that tells a record apart from others of its type, such as "Subject: Spring renewal". */
/**
 * What a listed record is, read for the viewer. Everything past `readable` is
 * present only for a readable entity, holding only values the viewer may read.
 * `checkRecord.ts` decides which of them read as its title and facts.
 */
export interface RecordDetail {
  /** The asset kind, such as "entity" or "datatable". */
  kind: string;
  readable: boolean;
  name?: string | null;
  /** The value of the property its type's summary card shows as the title. */
  card_title?: string | number | null;
  /** The properties its type's summary card shows, in order. */
  card_fields?: string[] | null;
  /** Its short scalar property values. */
  properties?: Record<string, string | number | boolean>;
  /** Names of the records it is linked to, the first few. */
  linked?: string[];
  linked_total?: number;
}

export interface CheckState {
  status: "passing" | "failing" | null;
  checked_at: string | null;
  trigger?: string | null;
  fingerprint?: string | null;
  /** Access work finished and the next check waits for it to be applied everywhere. */
  waiting_for_access?: boolean;
  /** How long after a problem is first seen it is checked again to confirm it. */
  confirm_after_seconds: number;
  pending: { job_id: string; status: string; error?: string | null } | null;
  result: CheckResult | null;
  /** What each record the result lists is, for the viewer. */
  records?: Record<string, RecordDetail>;
}

export const readChecks = (context: AccessContext) =>
  accessRequest<CheckState>(context, "/persona-checks");

export const runChecks = (context: AccessContext) =>
  accessRequest<{ job_id: string | null; state: CheckState }>(
    context,
    "/persona-checks",
    "POST",
  );

/** One persona's change to one kind of record, as the check listed it. */
export interface AcceptItem {
  persona_id: string;
  group: string;
}

/** Accept the named changes, or every listed change when `items` is left out. */
export const acceptDrift = (
  context: AccessContext,
  fingerprint: string,
  items?: AcceptItem[],
) =>
  accessRequest<CheckState>(context, "/persona-checks/accept", "POST", {
    fingerprint,
    ...(items ? { items } : {}),
  });

export const saveExpectations = (
  context: AccessContext,
  personaId: string,
  expectations: Expectation[],
) =>
  accessRequest<Persona>(
    context,
    `/personas/${encodeURIComponent(personaId)}/expectations`,
    "PUT",
    { expectations },
  );
