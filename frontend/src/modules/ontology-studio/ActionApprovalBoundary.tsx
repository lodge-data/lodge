import { useEffect, useState, type Dispatch, type SetStateAction } from "react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { OperationFormState } from "@/modules/admin/entityTypes/types";

import {
  approvalConfigurationError,
  approverRoleSummary,
  hasReviewer,
  matchesApproverRole,
  reviewsAgentOutput,
  toggleApproverRole,
  type ApproverRole,
} from "./ActionApprovalModel";

export function ActionApprovalBoundary({
  projectId,
  form,
  onFormChange,
}: {
  projectId: string;
  form: OperationFormState;
  onFormChange: Dispatch<SetStateAction<OperationFormState>>;
}) {
  const { t: i18nT } = useI18n();
  const [roles, setRoles] = useState<ApproverRole[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setRoles([]);
    apiFetch<ApproverRole[]>(
      `/ontology/operation-approver-roles?project_id=${encodeURIComponent(projectId)}`,
    )
      .then((result) => {
        if (active) setRoles(result);
      })
      .catch((cause: unknown) => {
        if (active)
          setError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Unable to load approver roles."),
          );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [projectId, attempt]);

  const restricted = Array.isArray(form.approvalPolicy.approver_roles);
  const selected = restricted
    ? (form.approvalPolicy.approver_roles as string[])
    : [];
  const unresolved = selected.filter(
    (ref) => !roles.some((role) => matchesApproverRole(role, ref)),
  );
  const validation = approvalConfigurationError(form);
  const agentTask = form.executionAdapter === "agent_task";
  const reviewOutput = reviewsAgentOutput(form);

  function setRolesPolicy(values: string[] | null) {
    onFormChange((current) => {
      const approvalPolicy = { ...current.approvalPolicy };
      if (values === null) delete approvalPolicy.approver_roles;
      else approvalPolicy.approver_roles = values;
      return { ...current, approvalPolicy };
    });
  }

  return (
    <fieldset className="space-y-3">
      <legend className="text-sm font-medium">{i18nT("Approval boundary")}</legend>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="radio"
          name="action-approval"
          checked={form.requiresApproval}
          onChange={() =>
            onFormChange((current) => ({
              ...current,
              requiresApproval: true,
              allowAutoExecute: false,
            }))
          }
        />
        {i18nT("Require approval")}
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="radio"
          name="action-approval"
          checked={!form.requiresApproval}
          onChange={() =>
            onFormChange((current) => {
              const approvalPolicy = { ...current.approvalPolicy };
              if (
                Array.isArray(approvalPolicy.approver_roles) &&
                approvalPolicy.approver_roles.length === 0
              )
                delete approvalPolicy.approver_roles;
              return { ...current, approvalPolicy, requiresApproval: false };
            })
          }
        />
        {i18nT("No approval required")}
      </label>
      {agentTask ? (
        <div className="space-y-1">
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={reviewOutput}
              onChange={(event) => {
                const checked = event.target.checked;
                onFormChange((current) => ({
                  ...current,
                  approvalPolicy: {
                    ...current.approvalPolicy,
                    review_agent_output: checked,
                  },
                }));
              }}
            />
            {i18nT("Review the agent's result before it is written")}
          </label>
          {!form.requiresApproval && reviewOutput ? (
            // "No approval required" above means no PRE-RUN approval -- it
            // reads as contradictory sitting next to a ticked "review the
            // agent's result" unless this says plainly that the run still
            // proceeds unapproved and the hold happens afterward, before any
            // write.
            <p className="pl-6 text-xs text-muted-foreground">
              {i18nT(
                "Runs without prior approval; the agent's result is held for review by {roles} before anything is written.",
                { roles: approverRoleSummary(roles, form) },
              )}
            </p>
          ) : null}
        </div>
      ) : null}
      {hasReviewer(form) ? (
        <div className="space-y-3 border-t pt-3">
          <fieldset className="space-y-2">
            <legend className="mb-2 text-sm font-medium">
              {i18nT("Who can approve?")}
            </legend>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="action-approver-scope"
                checked={!restricted}
                onChange={() => setRolesPolicy(null)}
              />
              {i18nT("Anyone with approval permission")}
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="action-approver-scope"
                checked={restricted}
                onChange={() => setRolesPolicy([])}
              />
              {i18nT("Selected roles")}
            </label>
            {restricted && (
              <div className="max-h-48 overflow-y-auto border-y py-1">
                {loading && (
                  <p className="p-2 text-xs" role="status">
                    {i18nT("Loading approver roles…")}
                  </p>
                )}
                {error && (
                  <div className="p-2 text-xs" role="alert">
                    <p>{error}</p>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => setAttempt((value) => value + 1)}
                    >
                      {i18nT("Retry role lookup")}
                    </Button>
                  </div>
                )}
                {!loading && !error && roles.length === 0 && (
                  <p className="p-2 text-xs">
                    {i18nT("No roles are available for this project.")}
                  </p>
                )}
                {roles.map((role) => (
                  <label
                    key={role.id}
                    className="flex cursor-pointer items-center gap-2 px-2 py-1.5 text-sm"
                  >
                    <input
                      type="checkbox"
                      checked={selected.some((ref) =>
                        matchesApproverRole(role, ref),
                      )}
                      onChange={() =>
                        setRolesPolicy(
                          toggleApproverRole(roles, selected, role),
                        )
                      }
                    />
                    <span>{role.name}</span>
                    <span className="ml-auto text-xs text-muted-foreground">
                      {role.project_id
                        ? i18nT("This project")
                        : role.scope === "tenant"
                          ? i18nT("Tenant role")
                          : i18nT("Project role")}
                    </span>
                  </label>
                ))}
                {unresolved.map((ref) => (
                  <label
                    key={ref}
                    className="flex items-center gap-2 px-2 py-1.5 text-sm"
                  >
                    <input
                      type="checkbox"
                      checked
                      onChange={() =>
                        setRolesPolicy(
                          selected.filter((value) => value !== ref),
                        )
                      }
                    />
                    <span>{i18nT("Saved role: {role}", { role: ref })}</span>
                  </label>
                ))}
              </div>
            )}
            <p className="text-xs text-muted-foreground">
              {i18nT("Members of selected roles still need permission to approve operations.")}
            </p>
            {validation && (
              <p role="alert" className="text-xs text-destructive">
                {validation}
              </p>
            )}
          </fieldset>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={form.approvalPolicy.allow_self_approval !== false}
              onChange={(event) => {
                const checked = event.target.checked;
                onFormChange((current) => ({
                  ...current,
                  approvalPolicy: {
                    ...current.approvalPolicy,
                    allow_self_approval: checked,
                  },
                }));
              }}
            />
            {reviewOutput
              ? i18nT(
                  "Allow the proposer, or whoever ran the agent, to approve",
                )
              : i18nT("Allow the proposer to approve their own request")}
          </label>
        </div>
      ) : null}
      {form.requiresApproval ? null : (
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={form.allowAutoExecute}
            onChange={(event) => {
              const checked = event.target.checked;
              onFormChange((current) => ({
                ...current,
                allowAutoExecute: checked,
              }));
            }}
          />
          {i18nT("Allow object rules to run this action")}
        </label>
      )}
    </fieldset>
  );
}
