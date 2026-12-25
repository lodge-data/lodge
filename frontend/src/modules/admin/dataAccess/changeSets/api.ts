import { accessRequest, type AccessContext } from "../api";

/** A kind of record a rule restricts, such as athletes. */
export interface RecordGroup {
  key: string;
  singular: string;
  plural: string;
  total: number;
}

export interface PersonGroupChange {
  total: number;
  before: number;
  after: number;
  /** Record ids this person starts seeing. */
  gained: string[];
  /** Record ids this person stops seeing. */
  lost: string[];
}

export interface PersonChange {
  ref: string;
  kind: string;
  principal_id: string;
  name: string;
  email: string | null;
  role: string | null;
  administrator: boolean;
  changed: boolean;
  groups: Record<string, PersonGroupChange>;
}

export interface ChangeWarning {
  code: string;
  message: string;
  /** "serious" when someone loses access they had; "review" asks for a second look. */
  severity: "serious" | "review";
}

export interface RuleChange {
  id: string;
  name: string;
  change:
    "created" | "changed" | "deleted" | "inputs_approved" | "inputs_withdrawn";
  description: string;
  /** Present when any one listed key opens the rule's records. */
  outline?: RuleOutline;
  /** A restricting rule: how many records it now covers. */
  records_matched?: number;
  /** A granting rule: how many people it gives keys to. */
  people_given_access?: number;
}

/** "Agreements open to people who hold any one of these in Athlete access:" and its keys. */
export interface RuleOutline {
  heading: string;
  items: string[];
}

/** What approving the change also approves for one data-reading rule. */
export interface InputApproval {
  rule: string;
  name: string;
  message: string;
  sources: { mapping_id: string; name: string; relationship_types: string[] }[];
}

export interface ChangePreview {
  groups: RecordGroup[];
  people: PersonChange[];
  rules: RuleChange[];
  /** Absent on previews computed before input approvals were reported. */
  inputs?: InputApproval[];
  warnings: ChangeWarning[];
  new_keys: number;
  error?: string;
}

export interface ApplyingJob {
  job_id: string;
  kind: "input_approve" | "rule_apply" | "rule_remove";
  status: string;
  processed: number;
  total: number | null;
  started_at: string | null;
  rule_name: string | null;
  source_kind: "existing" | "mapping" | null;
  mapping_name: string | null;
}

export interface CleanupLeft {
  op: string;
  id: string;
  message: string;
}

export interface AccessChange {
  id: string;
  title: string;
  summary: string;
  status: "pending" | "applied" | "rejected" | "reverted";
  requested_via: string;
  input_request_id: string | null;
  decided_at: string | null;
  decision_note: string | null;
  reverted_at: string | null;
  created_at: string;
  finishing: boolean;
  applied_result: { cleanup_left?: CleanupLeft[] } | null;
  /** Work the approval started, with progress. Empty until approved. */
  applying?: ApplyingJob[];
  preview: {
    job_id: string;
    status: string;
    processed: number;
    total: number | null;
    error: string | null;
    result: ChangePreview | null;
  } | null;
}

export interface SpotCheck {
  can_open: boolean;
  change: "gains" | "loses" | null;
  reason: string;
}

export interface PersonSpotCheck {
  person: { ref: string; name: string; role: string | null };
  total: number;
  records: (SpotCheck & { id: string; name: string; group: string })[];
}

export interface RecordSpotCheck {
  record: { id: string; name: string; group: string };
  people: (SpotCheck & { ref: string; name: string; role: string | null })[];
}

export interface LivePersonCounts {
  total: number;
  count: number;
  matches_preview?: boolean;
  preview_count?: number | null;
}

export interface LivePerson {
  ref: string;
  kind: string;
  principal_id: string;
  name: string;
  email: string | null;
  role: string | null;
  administrator: boolean;
  groups: Record<string, LivePersonCounts>;
}

interface LiveBase {
  groups: RecordGroup[];
  rules_applying: number;
  records_on_hold: number;
}

export interface LiveSummary extends LiveBase {
  view: "summary";
  people: LivePerson[];
  /** Data-driven grants that give nobody a key right now, with why. */
  warnings: ChangeWarning[];
  preview_comparison?: { change_set_id: string; mismatches: number };
}

export interface LivePersonView extends LiveBase {
  view: "person";
  person: { name: string; role: string | null } | null;
  records: {
    id: string;
    name: string;
    group: string;
    can_open: boolean;
    reason: string;
  }[];
}

export interface LiveRecordView extends LiveBase {
  view: "record";
  record: { id: string; name: string; group: string } | null;
  people: { ref: string; name: string; can_open: boolean; reason: string }[];
}

export type WhoSeesWhatResult = LiveSummary | LivePersonView | LiveRecordView;

export interface WhoSeesWhatRequest {
  view: "summary" | "person" | "record";
  change_set_id?: string;
  principal_kind?: string;
  principal_id?: string;
  record_id?: string;
}

const changePath = (id: string) => `/change-sets/${encodeURIComponent(id)}`;

export const fetchChange = (context: AccessContext, id: string) =>
  accessRequest<AccessChange>(context, changePath(id));

export const fetchChanges = (context: AccessContext) =>
  accessRequest<{ change_sets: AccessChange[] }>(
    context,
    "/change-sets?limit=20",
  );

export const decideChange = (
  context: AccessContext,
  id: string,
  decision: "approve" | "reject",
  note?: string,
) =>
  accessRequest<AccessChange>(
    context,
    `${changePath(id)}/${decision}`,
    "POST",
    note ? { note } : {},
  );

export const revertChange = (context: AccessContext, id: string) =>
  accessRequest<AccessChange>(context, `${changePath(id)}/revert`, "POST");

/** Records per page of one person's spot check. */
export const SPOT_CHECK_PAGE = 50;

export const explainPerson = (
  context: AccessContext,
  id: string,
  person: { kind: string; principal_id: string },
  offset = 0,
) =>
  accessRequest<PersonSpotCheck>(
    context,
    `${changePath(id)}/people/${encodeURIComponent(person.kind)}/${encodeURIComponent(
      person.principal_id,
    )}?limit=${SPOT_CHECK_PAGE}&offset=${offset}`,
  );

export const explainRecord = (
  context: AccessContext,
  id: string,
  recordId: string,
) =>
  accessRequest<RecordSpotCheck>(
    context,
    `${changePath(id)}/records/${encodeURIComponent(recordId)}`,
  );

export const startWhoSeesWhat = (
  context: AccessContext,
  request: WhoSeesWhatRequest,
) =>
  accessRequest<{ job_id: string }>(context, "/who-sees-what", "POST", request);
