/**
 * Access change sets: read a project's access setup, draft a change for a
 * person to approve, and check who would see what before asking.
 *
 * Exposed as `client.access(projectId)`. A draft changes nothing. A person
 * approves, rejects or reverts it in Lodge, so this module has no method for
 * those: an API key cannot make them. After approval, `whoSeesWhat` with the
 * change's id confirms that live access matches the preview.
 *
 * This module is not part of the App Workspace sandbox. An app never drafts
 * access to its own data.
 */

import { sleep } from "./http_resilience.js";
import type { Query, WriteTransport } from "./transport.js";

const UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export class AccessRequestError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "AccessRequestError";
  }
}

function identifier(value: string, label: string): string {
  if (!UUID.test(value)) throw new AccessRequestError(`${label} must be a UUID.`);
  return value;
}

/** One step of a change. The `op` tag picks the shape; see the API reference. */
export type AccessOperation =
  | { op: "create_dimension"; id?: string; kind?: "scope" | "marking"; key: string; name: string }
  | { op: "rename_dimension"; dimension_id: string; name: string }
  | { op: "delete_dimension"; dimension_id: string }
  | { op: "create_key"; id?: string; dimension_id: string; value: string; name?: string; sealed?: boolean }
  | { op: "rename_key"; dimension_id: string; key_id: string; name: string }
  | { op: "delete_key"; dimension_id: string; key_id: string }
  | { op: "create_rule"; id?: string; name: string; enabled?: boolean; definition: Record<string, unknown> }
  | {
      op: "update_rule";
      rule_id: string;
      expected_version: number;
      name?: string;
      enabled?: boolean;
      definition?: Record<string, unknown>;
    }
  | { op: "delete_rule"; rule_id: string }
  | {
      op: "create_role";
      id?: string;
      key: string;
      name: string;
      description?: string;
      capabilities?: string[];
      copy_from_role_id?: string;
    }
  | { op: "update_role"; role_id: string; name?: string; description?: string; capabilities?: string[] }
  | { op: "delete_role"; role_id: string }
  | { op: "set_member_role"; user_id: string; role_id: string }
  | { op: "remove_member"; user_id: string }
  | {
      op: "set_person_links";
      principal_kind: "user" | "service_account" | "guest";
      principal_id: string;
      entity_ids: string[];
    }
  | { op: "approve_rule_inputs"; rule_id: string }
  | { op: "revoke_rule_inputs"; rule_id: string; approval_ids: string[] };

export interface AccessChangeDraft {
  /** What a person reads on the approval card. */
  title: string;
  summary?: string;
  operations: AccessOperation[];
  /** Retrying with the same key and body returns the first draft. */
  idempotency_key?: string;
}

export interface AccessValidation {
  valid: boolean;
  error: string | null;
  /** 1-based index of the operation that failed. */
  operation: number | null;
}

export interface PersonGroupCounts {
  total: number;
  before: number;
  after: number;
  gained: string[];
  lost: string[];
  after_digest: string;
}

export interface PersonPreview {
  ref: string;
  name: string;
  email: string | null;
  role: string | null;
  administrator: boolean;
  changed: boolean;
  /** Keyed by record group, such as `entity:athlete`. */
  groups: Record<string, PersonGroupCounts>;
}

export interface AccessWarning {
  code:
    | "loses_everything"
    | "administrator_restricted"
    | "rule_matches_nothing"
    | "rule_closes_records"
    | "rule_gives_nobody_access";
  message: string;
  ref?: string;
  group?: string;
  rule?: string;
}

export interface AccessChangePreview {
  kind: "change_set_preview";
  change_set_id: string;
  groups: { key: string; singular: string; plural: string; total: number }[];
  people: PersonPreview[];
  rules: {
    id: string;
    name: string;
    change: "created" | "changed" | "deleted";
    description: string;
    records_matched?: number;
    /** Records the rule finds no value on, so nobody can open them. */
    records_closed?: number;
    people_given_access?: number;
  }[];
  warnings: AccessWarning[];
  new_keys: number;
  error?: string;
}

export interface AccessChange {
  id: string;
  project_id: string;
  title: string;
  summary: string;
  status: "pending" | "applied" | "rejected" | "reverted";
  operations: AccessOperation[];
  /** True while the worker removes keys the change stopped using. */
  finishing: boolean;
  preview: {
    job_id: string;
    status: string;
    error: string | null;
    result: AccessChangePreview | null;
  } | null;
  [key: string]: unknown;
}

export interface SpotCheckLine {
  can_open: boolean;
  /** `gains`, `loses`, or null when the change leaves it as it is. */
  change: "gains" | "loses" | null;
  /** One line, such as "because Theo Harlan manages this athlete". */
  reason: string;
}

export interface WhoSeesWhatRequest {
  view?: "summary" | "person" | "record";
  /** In the summary view, compare live access with this change's preview. */
  changeSetId?: string;
  principalKind?: "user" | "service_account" | "guest";
  principalId?: string;
  recordId?: string;
  group?: string;
}

export interface WhoSeesWhatJob {
  job_id: string;
  status: string;
  error: string | null;
  result: Record<string, unknown> | null;
}

const FINISHED = new Set(["succeeded", "failed", "cancelled"]);

export function createAccess(transport: WriteTransport, projectId: string) {
  const base = `/admin/access/projects/${encodeURIComponent(identifier(projectId, "projectId"))}`;
  const get = (path: string, query: Query = {}) => transport.get(base + path, query);
  const post = (path: string, body: unknown) => transport.post(base + path, {}, body);

  function startWhoSeesWhat(request: WhoSeesWhatRequest = {}): Promise<{ job_id: string }> {
    return post("/who-sees-what", {
      view: request.view ?? "summary",
      ...(request.changeSetId ? { change_set_id: identifier(request.changeSetId, "changeSetId") } : {}),
      ...(request.principalKind ? { principal_kind: request.principalKind } : {}),
      ...(request.principalId ? { principal_id: request.principalId } : {}),
      ...(request.recordId ? { record_id: identifier(request.recordId, "recordId") } : {}),
      ...(request.group ? { group: request.group } : {}),
    }) as Promise<{ job_id: string }>;
  }

  function getWhoSeesWhat(jobId: string): Promise<WhoSeesWhatJob> {
    return get(`/who-sees-what/${identifier(jobId, "jobId")}`) as Promise<WhoSeesWhatJob>;
  }

  return {
    /** Dimensions, keys, rules in plain English, roles, members and person links. */
    getSetup: () => get("/setup") as Promise<Record<string, unknown>>,
    /** Check a draft exactly as approval would, saving nothing. */
    validateChange: (draft: AccessChangeDraft) =>
      post("/change-sets/validate", draft) as Promise<AccessValidation>,
    /** Save a checked draft and ask a person to approve it. */
    draftChange: (draft: AccessChangeDraft) =>
      post("/change-sets", draft) as Promise<AccessChange>,
    listChanges(options: { status?: AccessChange["status"]; limit?: number; offset?: number } = {}) {
      return get("/change-sets", {
        ...(options.status ? { status: options.status } : {}),
        ...(options.limit !== undefined ? { limit: options.limit } : {}),
        ...(options.offset !== undefined ? { offset: options.offset } : {}),
      }) as Promise<{ change_sets: AccessChange[] }>;
    },
    /** One change with its preview: per person before and after, and warnings. */
    getChange: (changeId: string) =>
      get(`/change-sets/${identifier(changeId, "changeId")}`) as Promise<AccessChange>,
    /** After a drafted change, the records one person sees, with reasons. */
    explainChangeForPerson(
      changeId: string,
      principalKind: "user" | "service_account" | "guest",
      principalId: string,
      options: { limit?: number; offset?: number } = {},
    ) {
      return get(
        `/change-sets/${identifier(changeId, "changeId")}/people/${principalKind}/${encodeURIComponent(principalId)}`,
        {
          ...(options.limit !== undefined ? { limit: options.limit } : {}),
          ...(options.offset !== undefined ? { offset: options.offset } : {}),
        },
      ) as Promise<{
        person: { ref: string; name: string; role: string | null };
        total: number;
        records: (SpotCheckLine & { id: string; name: string; group: string })[];
      }>;
    },
    /** After a drafted change, who sees one record, with reasons. */
    explainChangeForRecord: (changeId: string, recordId: string) =>
      get(
        `/change-sets/${identifier(changeId, "changeId")}/records/${identifier(recordId, "recordId")}`,
      ) as Promise<{
        record: { id: string; name: string; group: string };
        people: (SpotCheckLine & { ref: string; name: string; role: string | null })[];
      }>,
    startWhoSeesWhat,
    getWhoSeesWhat,
    /** Start a live who-sees-what read and wait for its result. */
    async whoSeesWhat(
      request: WhoSeesWhatRequest = {},
      options: { pollMs?: number; timeoutMs?: number } = {},
    ): Promise<WhoSeesWhatJob> {
      const pollMs = options.pollMs ?? 1000;
      const deadline = Date.now() + (options.timeoutMs ?? 120_000);
      const { job_id } = await startWhoSeesWhat(request);
      for (;;) {
        const job = await getWhoSeesWhat(job_id);
        if (FINISHED.has(job.status)) return job;
        if (Date.now() >= deadline)
          throw new AccessRequestError(`Who sees what is still running; read job ${job_id} later.`);
        await sleep(pollMs);
      }
    },
  };
}

export type Access = ReturnType<typeof createAccess>;
