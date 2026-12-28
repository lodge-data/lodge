/**
 * Operation reads and writes, one module for every Lodge client.
 *
 * Like the ontology module, this is inlined into the App Workspace sandbox's
 * `@lodge/sdk` and exposed by the published package as
 * `client.operations(projectId)`. Only the transport differs, so an app that
 * applies operations moves to an external deployment without a rewrite.
 *
 * This is the first *mutating* surface to become portable, which is why the
 * validation lives here rather than in the host: the sandbox host still
 * re-checks every route it proxies, but an external caller has no host in
 * front of it and deserves the same argument errors before a request is
 * spent.
 */

import type { EntityRecord } from "./ontology_types.js";
import type {
  OperationTypeRecord,
  OperationRunRecord,
  ListOperationTypesOptions,
  ApplyOperationOptions,
  ListOperationRunsOptions,
  ApproveOperationRunOptions,
  OperationEventRecord,
  CreateEntityInput,
} from "./operation_types.js";
import type { Query, RequestOptions, WriteTransport } from "./transport.js";
import { createEntityEvidenceWrites } from "./entity_evidence.js";

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const OPERATION_NAME_PATTERN = /^[A-Za-z0-9_]{1,64}$/;

// How many times a save is asked about again after its request timed out. The
// sandbox gives up on a request after 30 seconds; the save goes on in Lodge.
const UNANSWERED_RETRIES = 3;

// The sandbox's own message (frontend/public/app-preview-host.html). An external
// transport has no such limit.
const timedOut = (error: unknown): boolean =>
  error instanceof Error && error.message === "Lodge data request timed out.";

function newKey(): string {
  if (typeof globalThis.crypto?.randomUUID === "function")
    return globalThis.crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export class OperationRequestError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OperationRequestError";
  }
}

function invalid(message: string): never {
  throw new OperationRequestError(message);
}

function options(
  value: unknown,
  name: string,
  allowed: string[],
): Record<string, unknown> {
  if (value == null) return {};
  if (typeof value !== "object" || Array.isArray(value))
    invalid(`${name} options must be an object.`);
  const object = value as Record<string, unknown>;
  for (const key of Object.keys(object)) {
    if (!allowed.includes(key)) invalid(`Unknown ${name} option: ${key}`);
  }
  return object;
}

function uuid(value: unknown, name: string): string {
  if (typeof value !== "string" || !UUID_PATTERN.test(value))
    invalid(`${name} must be a UUID.`);
  return value as string;
}

function optionalBoolean(value: unknown, name: string): boolean | undefined {
  if (value == null) return undefined;
  if (typeof value !== "boolean") invalid(`${name} must be a boolean.`);
  return value as boolean;
}

/**
 * Operation parameters and target properties are caller-defined maps. We
 * check the container, not the values: the operation type's own schema is
 * the authority and the server answers 422 on a mismatch. Guessing at value
 * rules here would reject valid operations the moment a type gains a field.
 */
function jsonObject(value: unknown, name: string): Record<string, unknown> {
  if (value == null) return {};
  if (typeof value !== "object" || Array.isArray(value))
    invalid(`${name} must be an object.`);
  return value as Record<string, unknown>;
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object"
    ? (value as Record<string, unknown>)
    : {};
}

function runRecord(value: unknown, context: string): OperationRunRecord {
  const object = record(value);
  if (typeof object.id !== "string" || typeof object.status !== "string")
    invalid(`${context} did not return an operation run.`);
  return object as OperationRunRecord;
}

export function createOperations(transport: WriteTransport, projectId: string) {
  if (typeof projectId !== "string" || !projectId)
    invalid("projectId is required.");
  const scoped = (query: Query = {}): Query => ({
    project_id: projectId,
    ...query,
  });
  const runPath = (runId: string, suffix: string) =>
    `/ontology/operation-runs/${encodeURIComponent(runId)}${suffix}`;

  async function listOperationTypes(
    opts: ListOperationTypesOptions = {},
  ): Promise<OperationTypeRecord[]> {
    const o = options(opts, "listOperationTypes", [
      "targetEntityType",
      "includeArchived",
    ]);
    const includeArchived = optionalBoolean(
      o.includeArchived,
      "includeArchived",
    );
    if (
      o.targetEntityType != null &&
      (typeof o.targetEntityType !== "string" || o.targetEntityType.length > 64)
    ) {
      invalid("targetEntityType must be a string of at most 64 characters.");
    }
    const result = await transport.get(
      "/ontology/operation-types",
      scoped({
        ...(o.targetEntityType == null
          ? {}
          : { target_entity_type: o.targetEntityType as string }),
        ...(includeArchived === undefined
          ? {}
          : { include_archived: includeArchived }),
      }),
    );
    return Array.isArray(result) ? (result as OperationTypeRecord[]) : [];
  }

  /**
   * Resolve a name or id to a live operation type id.
   *
   * Archived types are excluded rather than left to the server: applying to
   * an archived type fails deep in execution with an opaque error, while
   * here the caller gets back the name they passed.
   */
  let operationTypesCache: Promise<OperationTypeRecord[]> | undefined;
  function cachedOperationTypes(): Promise<OperationTypeRecord[]> {
    if (!operationTypesCache) {
      operationTypesCache = listOperationTypes().then(
        (types) => types as OperationTypeRecord[],
        (error) => {
          operationTypesCache = undefined;
          throw error;
        },
      );
    }
    return operationTypesCache;
  }

  async function resolveOperationTypeId(
    operationTypeName: string | undefined,
    operationTypeId: string | undefined,
  ): Promise<string> {
    if (Boolean(operationTypeId) === Boolean(operationTypeName))
      invalid("Provide exactly one of operationTypeName or operationTypeId.");
    if (operationTypeId !== undefined) uuid(operationTypeId, "operationTypeId");
    if (
      operationTypeName !== undefined &&
      (typeof operationTypeName !== "string" ||
        !OPERATION_NAME_PATTERN.test(operationTypeName))
    ) {
      invalid(
        "operationTypeName must contain only letters, numbers, and underscores.",
      );
    }
    const find = (operationTypes: OperationTypeRecord[]) =>
      operationTypes.find(
        (operationType) =>
          (operationTypeId
            ? operationType.id === operationTypeId
            : operationType.name === operationTypeName) &&
          operationType.status !== "archived",
      );
    // Types rarely change; listing them on every apply was a full extra round
    // trip per click. A miss refetches once, so a type created or archived
    // since the last list is still seen.
    let match = find(await cachedOperationTypes());
    if (!match) {
      operationTypesCache = undefined;
      match = find(await cachedOperationTypes());
    }
    if (!match)
      invalid(
        `Operation type not found: ${operationTypeName ?? operationTypeId}`,
      );
    return (match as OperationTypeRecord).id;
  }

  // Saves to one record reach Lodge in the order the app made them, so moving a
  // card there and back quickly ends where the person left it. Saves to
  // different records do not wait for each other.
  const lastSave = new Map<string, Promise<unknown>>();
  async function afterEarlierSaves<T>(
    targetEntityId: string,
    save: () => Promise<T>,
  ): Promise<T> {
    const earlier = lastSave.get(targetEntityId);
    const mine = earlier ? earlier.then(save, save) : save();
    lastSave.set(targetEntityId, mine);
    try {
      return await mine;
    } finally {
      if (lastSave.get(targetEntityId) === mine)
        lastSave.delete(targetEntityId);
    }
  }

  async function apply(
    operationTypeName: string | undefined,
    operationTypeId: string | undefined,
    opts: ApplyOperationOptions,
  ): Promise<OperationRunRecord> {
    const o = options(opts, "applyOperation", [
      "targetEntityId",
      "parameters",
      "approval",
      "idempotencyKey",
    ]);
    if (o.approval != null && o.approval !== "host" && o.approval !== "app")
      invalid('approval must be "host" or "app".');
    if (
      o.idempotencyKey != null &&
      (typeof o.idempotencyKey !== "string" ||
        !/^[\x21-\x7e]{1,200}$/.test(o.idempotencyKey))
    )
      invalid(
        "idempotencyKey must be 1-200 visible ASCII characters, such as a UUID.",
      );
    const callerKey = o.idempotencyKey as string | undefined;
    // Where requests time out, every save carries a key, so one that got no
    // answer can be asked about again: Lodge answers a repeated key with the
    // first request's outcome.
    const key = callerKey ?? (transport.timesOut ? newKey() : undefined);
    const requestOptions: RequestOptions | undefined =
      o.approval === "app" || key != null
        ? {
            ...(o.approval === "app" ? { approval: "app" as const } : {}),
            ...(key != null ? { idempotencyKey: key } : {}),
          }
        : undefined;
    const targetEntityId = uuid(o.targetEntityId, "targetEntityId");
    const parameters = jsonObject(o.parameters, "parameters");
    return afterEarlierSaves(targetEntityId, async () => {
      const resolvedId = await resolveOperationTypeId(
        operationTypeName,
        operationTypeId,
      );
      const body = {
        operation_type_id: resolvedId,
        target_entity_id: targetEntityId,
        parameters,
        // Executed in the same request when the policy approves it on
        // creation; anything else comes back unexecuted as before.
        execute: true,
      };
      let asked = 0;
      const send = async (): Promise<unknown> => {
        try {
          return await transport.post(
            "/ontology/operation-runs",
            scoped(),
            body,
            requestOptions,
          );
        } catch (error) {
          if (key == null || !timedOut(error) || asked >= UNANSWERED_RETRIES)
            throw error;
          asked += 1;
          return send();
        }
      };
      const created = runRecord(await send(), "Creating an operation run");
      // A run the project's policy approved on creation runs immediately. A
      // server that predates create-and-execute returns it still approved. A
      // repeated or caller-keyed request may be answered with a run the first
      // one is executing, not one to start again.
      if (created.status !== "approved" || callerKey != null || asked > 0)
        return created;
      return runRecord(
        await transport.post(runPath(created.id, "/execute"), scoped(), {}),
        "Executing an operation run",
      );
    });
  }

  const decide = async (
    runId: unknown,
    suffix: "/approve" | "/cancel" | "/request-revision" | "/execute",
    context: string,
    body: Record<string, unknown> = {},
  ): Promise<OperationRunRecord> =>
    runRecord(
      await transport.post(
        runPath(uuid(runId, "runId"), suffix),
        scoped(),
        body,
      ),
      context,
    );

  async function updateRun(
    runId: unknown,
    value: unknown,
    field: "parameters" | "properties",
  ): Promise<OperationRunRecord> {
    const id = uuid(runId, "runId");
    const body =
      field === "parameters"
        ? { parameters: jsonObject(value, "parameters") }
        : { properties: jsonObject(value, "properties") };
    const suffix =
      field === "parameters" ? "/parameters" : "/target-properties";
    return runRecord(
      await transport.patch(runPath(id, suffix), scoped(), body),
      `Updating run ${field}`,
    );
  }

  return {
    ...createEntityEvidenceWrites(transport),
    listOperationTypes,

    /**
     * The operations recorded against one entity.
     *
     * Scoped by `project_id` like every other read here: the route enforces
     * it, so an entity id from another project reads as not found.
     */
    getEntityOperations(entityId: string): Promise<unknown> {
      const id = uuid(entityId, "entityId");
      return transport.get(
        `/ontology/entities/${encodeURIComponent(id)}/operations`,
        scoped(),
      );
    },

    applyOperation(
      operationTypeName: string,
      opts: ApplyOperationOptions,
    ): Promise<OperationRunRecord> {
      return apply(operationTypeName, undefined, opts);
    },

    applyOperationById(
      operationTypeId: string,
      opts: ApplyOperationOptions,
    ): Promise<OperationRunRecord> {
      return apply(undefined, operationTypeId, opts);
    },

    /**
     * Operation runs in this project, newest first. Pass
     * `{ status: ["pending_approval", "pending_output_review"] }` for the runs
     * awaiting a decision.
     */
    async listOperationRuns(
      opts: ListOperationRunsOptions = {},
    ): Promise<OperationRunRecord[]> {
      const o = options(opts, "listOperationRuns", [
        "status",
        "targetEntityId",
        "limit",
      ]);
      const statuses =
        o.status == null
          ? null
          : Array.isArray(o.status)
            ? (o.status as unknown[])
            : [o.status];
      if (
        statuses != null &&
        (statuses.length === 0 ||
          statuses.some(
            (status) =>
              typeof status !== "string" || !/^[a-z_]{1,32}$/.test(status),
          ))
      )
        invalid(
          "status must be a run status such as pending_approval, or a list of them.",
        );
      if (
        o.limit != null &&
        (!Number.isInteger(o.limit) ||
          (o.limit as number) < 1 ||
          (o.limit as number) > 500)
      )
        invalid("limit must be an integer from 1 to 500.");
      const result = await transport.get(
        "/ontology/operation-runs",
        scoped({
          ...(statuses == null ? {} : { status: statuses.join(",") }),
          ...(o.targetEntityId == null
            ? {}
            : { target_entity_id: uuid(o.targetEntityId, "targetEntityId") }),
          ...(o.limit == null ? {} : { limit: o.limit as number }),
        }),
      );
      return Array.isArray(result) ? (result as OperationRunRecord[]) : [];
    },

    /**
     * Approve a pending run as the signed-in user and, by default, execute
     * it. The server applies the same capability and required-role checks as
     * Lodge's own approvals queue. Returns the final run: `succeeded` (or
     * `executing` for a deferred adapter) after execution, `approved` when
     * `execute: false`. A `pending_output_review` run holds an agent's output
     * for a person to review in Lodge; app code is refused it (403).
     *
     * Reviewer decisions belong to a signed-in person: inside App Workspace
     * this acts as the viewing user. Approval and revision are not part of the
     * public API-key contract, so a project-scoped key is refused (403).
     */
    async approveOperationRun(
      runId: string,
      opts: ApproveOperationRunOptions = {},
    ): Promise<OperationRunRecord> {
      const o = options(opts, "approveOperationRun", [
        "execute",
        "expectedVersion",
      ]);
      const execute = optionalBoolean(o.execute, "execute") ?? true;
      if (
        o.expectedVersion != null &&
        (typeof o.expectedVersion !== "string" ||
          !/^[0-9a-f]{1,64}$/.test(o.expectedVersion))
      )
        invalid("expectedVersion must be a run's review_version.");
      const approved = await decide(
        runId,
        "/approve",
        "Approving an operation run",
        o.expectedVersion == null
          ? {}
          : { expected_version: o.expectedVersion },
      );
      if (!execute || approved.status !== "approved") return approved;
      return decide(approved.id, "/execute", "Executing an operation run");
    },

    /** Reject (cancel) a run that has not finished. */
    rejectOperationRun(runId: string): Promise<OperationRunRecord> {
      return decide(runId, "/cancel", "Rejecting an operation run");
    },

    /**
     * Send the target back for revision. Allowed only when the operation
     * type declares the `request_revision` review decision; the run ends
     * cancelled and the target moves to the type's revision state.
     */
    requestOperationRunRevision(runId: string): Promise<OperationRunRecord> {
      return decide(
        runId,
        "/request-revision",
        "Requesting a revision of an operation run",
      );
    },

    /** The run's audit trail, oldest first: created, approved, executed... */
    async getOperationRunEvents(
      runId: string,
    ): Promise<OperationEventRecord[]> {
      const result = await transport.get(
        runPath(uuid(runId, "runId"), "/events"),
        scoped(),
      );
      return Array.isArray(result) ? (result as OperationEventRecord[]) : [];
    },

    updateOperationRunParameters(
      runId: string,
      parameters: Record<string, unknown>,
    ): Promise<OperationRunRecord> {
      return updateRun(runId, parameters, "parameters");
    },

    updateOperationRunTargetProperties(
      runId: string,
      properties: Record<string, unknown>,
    ): Promise<OperationRunRecord> {
      return updateRun(runId, properties, "properties");
    },

    /**
     * Create an object, such as the receipt an uploaded photo belongs to.
     * An operational type starts its lifecycle at its initial state, so the
     * project's rules for that state run. `evidenceFileIds` (from
     * `uploadFile`) are recorded as the object's media evidence; an agent
     * that later acts on the object is handed those files.
     */
    async createEntity(input: CreateEntityInput): Promise<EntityRecord> {
      const o = options(input, "createEntity", [
        "entityType",
        "name",
        "properties",
        "evidenceFileIds",
      ]);
      if (typeof o.entityType !== "string" || !o.entityType.trim())
        invalid("createEntity requires an entityType.");
      if (typeof o.name !== "string" || !o.name.trim())
        invalid("createEntity requires a name.");
      const fileIds = o.evidenceFileIds ?? [];
      if (!Array.isArray(fileIds)) invalid("evidenceFileIds must be an array.");
      return record(
        await transport.post(
          "/ontology/entities",
          {},
          {
            project_id: projectId,
            entity_type: o.entityType,
            canonical_name: o.name,
            properties: jsonObject(o.properties, "properties"),
            evidence_file_ids: fileIds.map((id, i) =>
              uuid(id, `evidenceFileIds[${i}]`),
            ),
          },
        ),
      ) as EntityRecord;
    },
  };
}

export type Operations = ReturnType<typeof createOperations>;
