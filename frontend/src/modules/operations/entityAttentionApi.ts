/**
 * The two reads behind "what would resolve this alert".
 *
 * Both routes already existed. The alerts feature adds no endpoint here on
 * purpose: an operation an object can accept is a question the operations
 * runtime already answers, and a second answer computed in the panel would
 * drift from the one the runtime enforces at execute time.
 */

import { apiFetch } from "@/api/client";
import type { OperationRunSummary } from "@/modules/approvals/api";

export interface EntityOperationType {
  id: string;
  name: string;
  display_name: string;
  description: string | null;
  /** The states this operation may be applied FROM. Empty means unrestricted,
   *  which is the runtime's own reading of the column. */
  allowed_source_states: string[];
  resulting_state: string | null;
  parameter_schema: Record<string, unknown>;
  adapter_config: Record<string, unknown>;
  approval_policy: Record<string, unknown>;
  requires_approval?: boolean;
}

interface EntityOperationsResponse {
  operation_types: EntityOperationType[];
  runs: unknown[];
}

export async function getEntityOperations(
  entityId: string,
  signal?: AbortSignal,
): Promise<EntityOperationType[]> {
  const body = await apiFetch<EntityOperationsResponse>(
    `/ontology/entities/${encodeURIComponent(entityId)}/operations`,
    { signal },
  );
  return body.operation_types ?? [];
}

/**
 * The operations that would actually move this object out of where it is.
 *
 * THIS FILTER IS THE FEATURE. An entity's operation list is every action
 * defined for its type, most of which do not apply to an object sitting in
 * ``stuck``; handing an operator that list is handing them the manual. An
 * operation whose ``allowed_source_states`` admits the object's CURRENT state
 * is, precisely, one the runtime would accept right now -- so the filtered
 * list is the answer to "what do I do about this" rather than a menu.
 *
 * An operation with an EMPTY ``allowed_source_states`` is unrestricted and
 * therefore always applies; that is the runtime's own reading, and treating
 * empty as "matches nothing" would hide every action a type never bothered to
 * constrain.
 *
 * With no known state nothing is offered. Guessing would be offering an action
 * the runtime may refuse, on a panel whose whole job is to be the one place
 * that says what will work.
 */
export function operationsAdmittingState(
  operations: readonly EntityOperationType[],
  state: string | null | undefined,
): EntityOperationType[] {
  if (!state) return [];
  return operations.filter(
    (operation) =>
      operation.allowed_source_states.length === 0 ||
      operation.allowed_source_states.includes(state),
  );
}

/**
 * Whether this operation can be proposed without an authoring form.
 *
 * A required parameter has to come from somewhere, and this panel is not the
 * place to collect one. Offering the button anyway would produce a 422 the
 * operator cannot act on; naming the operation and saying it needs parameters
 * is the honest half of the same answer.
 */
export function needsParameters(operation: EntityOperationType): boolean {
  const required = (operation.parameter_schema as { required?: unknown })
    ?.required;
  return Array.isArray(required) && required.length > 0;
}

export async function proposeOperationRun(
  operationTypeId: string,
  targetEntityId: string,
  parameters: Record<string, unknown> = {},
  sourceRefs: Array<Record<string, unknown>> = [],
): Promise<OperationRunSummary> {
  return apiFetch<OperationRunSummary>("/ontology/operation-runs", {
    method: "POST",
    body: JSON.stringify({
      operation_type_id: operationTypeId,
      target_entity_id: targetEntityId,
      parameters,
      source_refs: sourceRefs,
    }),
  });
}

/** Create a run and execute it in the same request when its approval policy
 *  allows; otherwise it comes back waiting for approval. */
export async function runOperationNow(
  operationTypeId: string,
  targetEntityId: string,
  parameters: Record<string, unknown> = {},
): Promise<OperationRunSummary> {
  return apiFetch<OperationRunSummary>("/ontology/operation-runs", {
    method: "POST",
    body: JSON.stringify({
      operation_type_id: operationTypeId,
      target_entity_id: targetEntityId,
      parameters,
      execute: true,
    }),
  });
}

export async function getEntityOperationRuns(
  projectId: string,
  entityId: string,
  signal?: AbortSignal,
): Promise<OperationRunSummary[]> {
  const params = new URLSearchParams({
    project_id: projectId,
    target_entity_id: entityId,
    limit: "100",
  });
  return apiFetch<OperationRunSummary[]>(
    `/ontology/operation-runs?${params.toString()}`,
    { signal },
  );
}
