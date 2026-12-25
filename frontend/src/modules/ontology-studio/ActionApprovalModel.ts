import type { OperationFormState } from "@/modules/admin/entityTypes/types";
import { defineSourceText } from "@/lib/i18n";

export interface ApproverRole {
  id: string;
  key: string;
  name: string;
  scope: string;
  project_id: string | null;
}

/** An agent_task action that holds what its agent reports for a reviewer
 * before anything is written (``approval_policy.review_agent_output``). */
export function reviewsAgentOutput(form: OperationFormState): boolean {
  return (
    form.executionAdapter === "agent_task" &&
    form.approvalPolicy.review_agent_output === true
  );
}

/** Whether anyone decides this action's runs: before they run, or after the
 * agent reports. Approver roles and self-approval apply to both. */
export function hasReviewer(form: OperationFormState): boolean {
  return form.requiresApproval || reviewsAgentOutput(form);
}

export function approvalConfigurationError(
  form: OperationFormState,
): string | null {
  return hasReviewer(form) &&
    Array.isArray(form.approvalPolicy.approver_roles) &&
    form.approvalPolicy.approver_roles.length === 0
    ? defineSourceText("Select at least one approver role.")
    : null;
}

/** Plain-language "who may approve" for the action's review step: role
 * names when restricted, or an explicit "anyone" statement when not. */
export function approverRoleSummary(
  roles: ApproverRole[],
  form: OperationFormState,
): string {
  if (!Array.isArray(form.approvalPolicy.approver_roles)) {
    return defineSourceText("Anyone with approval permission");
  }
  const refs = form.approvalPolicy.approver_roles as string[];
  if (refs.length === 0) return defineSourceText("No role selected yet");
  const names = refs.map(
    (ref) => roles.find((role) => matchesApproverRole(role, ref))?.name ?? ref,
  );
  return names.join(", ");
}

export function matchesApproverRole(
  role: ApproverRole,
  reference: string,
): boolean {
  return role.id === reference.toLowerCase() || role.key === reference;
}

export function toggleApproverRole(
  roles: ApproverRole[],
  selected: string[],
  role: ApproverRole,
): string[] {
  if (!selected.some((ref) => matchesApproverRole(role, ref)))
    return [...selected, role.id];
  return [
    ...new Set(
      selected.flatMap((ref) => {
        if (role.id === ref.toLowerCase()) return [];
        if (role.key === ref) {
          // A saved key authorizes every matching role. Narrow only the unchecked
          // role; keep the other currently authorized roles as explicit IDs.
          return roles
            .filter(
              (candidate) => candidate.key === ref && candidate.id !== role.id,
            )
            .map((candidate) => candidate.id);
        }
        return [ref];
      }),
    ),
  ];
}
