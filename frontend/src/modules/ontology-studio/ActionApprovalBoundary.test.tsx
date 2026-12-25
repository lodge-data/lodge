import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { EMPTY_OPERATION_FORM } from "@/modules/admin/entityTypes/types";
import {
  operationFormFromSummary,
  operationPayloadFromForm,
} from "@/modules/admin/entityTypes/operationFormUtils";
import { ActionApprovalBoundary } from "./ActionApprovalBoundary";
import {
  approvalConfigurationError,
  approverRoleSummary,
  hasReviewer,
  matchesApproverRole,
  toggleApproverRole,
  type ApproverRole,
} from "./ActionApprovalModel";

describe("action approval configuration", () => {
  it("requires a role selection only when restricting approval", () => {
    expect(approvalConfigurationError(EMPTY_OPERATION_FORM)).toBeNull();
    expect(
      approvalConfigurationError({
        ...EMPTY_OPERATION_FORM,
        approvalPolicy: { approver_roles: [] },
      }),
    ).toBe("Select at least one approver role.");
    expect(
      approvalConfigurationError({
        ...EMPTY_OPERATION_FORM,
        approvalPolicy: { approver_roles: ["quality"] },
      }),
    ).toBeNull();
  });

  it("names approver roles in the action view's plain-language summary", () => {
    const roles: ApproverRole[] = [
      { id: "role-1", key: "quality", name: "Quality reviewer", scope: "project", project_id: null },
      { id: "role-2", key: "legal", name: "Legal", scope: "project", project_id: null },
    ];
    expect(approverRoleSummary(roles, EMPTY_OPERATION_FORM)).toBe(
      "Anyone with approval permission",
    );
    expect(
      approverRoleSummary(roles, {
        ...EMPTY_OPERATION_FORM,
        approvalPolicy: { approver_roles: ["quality", "role-2"] },
      }),
    ).toBe("Quality reviewer, Legal");
    expect(
      approverRoleSummary(roles, {
        ...EMPTY_OPERATION_FORM,
        approvalPolicy: { approver_roles: [] },
      }),
    ).toBe("No role selected yet");
    // A role id the caller cannot resolve (e.g. not yet loaded) still shows
    // something rather than nothing.
    expect(
      approverRoleSummary(roles, {
        ...EMPTY_OPERATION_FORM,
        approvalPolicy: { approver_roles: ["unknown-role"] },
      }),
    ).toBe("unknown-role");
  });

  it("preserves other key-matched roles when unchecking one role", () => {
    const shared = {
      id: "shared",
      key: "quality",
      name: "Quality",
      scope: "project",
      project_id: null,
    };
    const local = { ...shared, id: "local", project_id: "project" };
    expect(matchesApproverRole(local, "quality")).toBe(true);
    expect(matchesApproverRole(shared, "quality")).toBe(true);
    expect(matchesApproverRole(local, "shared")).toBe(false);
    expect(
      toggleApproverRole([shared, local], ["quality", "other"], local),
    ).toEqual(["shared", "other"]);
    expect(toggleApproverRole([shared, local], ["shared"], local)).toEqual([
      "shared",
      "local",
    ]);
    expect(
      toggleApproverRole([shared, local], ["shared", "local"], local),
    ).toEqual(["shared"]);
  });

  it("preserves role restrictions and self-approval when editing and saving", () => {
    const policy = {
      approver_roles: ["quality", "role-uuid"],
      allow_self_approval: false,
      requires_approval: true,
      escalation: { hours: 24 },
    };
    const form = operationFormFromSummary({
      id: "action",
      name: "release",
      display_name: "Release",
      status: "active",
      allowed_source_states: [],
      resulting_state: null,
      execution_adapter: "noop",
      approval_policy: policy,
    });
    const payload = operationPayloadFromForm(
      { ...form, display_name: "Release material" },
      "material",
      "project",
    );
    expect(payload.approval_policy).toEqual({
      ...policy,
      allow_auto_execute: false,
    });
    const html = renderToStaticMarkup(
      <ActionApprovalBoundary
        projectId="project"
        form={form}
        onFormChange={() => {}}
      />,
    );
    expect(html).toContain("Selected roles");
    expect(html).toContain("Saved role: quality");
    expect(html).toContain("Allow the proposer to approve their own request");
    expect(html).not.toContain("Select at least one approver role.");
  });

  it("offers agent output review only on agent actions and keeps its reviewers", () => {
    const agentForm = {
      ...EMPTY_OPERATION_FORM,
      executionAdapter: "agent_task",
      requiresApproval: false,
      allowAutoExecute: true,
      approvalPolicy: {
        review_agent_output: true,
        approver_roles: ["quality"],
        allow_self_approval: false,
      },
    };
    expect(hasReviewer(agentForm)).toBe(true);
    const html = renderToStaticMarkup(
      <ActionApprovalBoundary
        projectId="project"
        form={agentForm}
        onFormChange={() => {}}
      />,
    );
    expect(html).toContain(
      "Review the agent&#x27;s result before it is written",
    );
    expect(html).toContain("Selected roles");
    expect(html).toContain(
      "Allow the proposer, or whoever ran the agent, to approve",
    );
    expect(
      operationPayloadFromForm(agentForm, "material", "project").approval_policy
        .review_agent_output,
    ).toBe(true);

    const plainForm = { ...agentForm, executionAdapter: "noop" };
    expect(hasReviewer(plainForm)).toBe(false);
    expect(
      renderToStaticMarkup(
        <ActionApprovalBoundary
          projectId="project"
          form={plainForm}
          onFormChange={() => {}}
        />,
      ),
    ).not.toContain("Review the agent");
    expect(
      operationPayloadFromForm(plainForm, "material", "project")
        .approval_policy,
    ).not.toHaveProperty("review_agent_output");
  });

  it("explains the no-prior-approval + review-after-run combination instead of leaving it contradictory", () => {
    // requiresApproval: false renders "No approval required"; review_agent_output:
    // true ticks "Review the agent's result before it is written". Read next to
    // each other with no connecting text this looks self-contradictory, so the
    // fix adds a plain sentence naming both facts together.
    const agentForm = {
      ...EMPTY_OPERATION_FORM,
      executionAdapter: "agent_task",
      requiresApproval: false,
      allowAutoExecute: true,
      approvalPolicy: {
        review_agent_output: true,
        approver_roles: ["quality"],
      },
    };
    const html = renderToStaticMarkup(
      <ActionApprovalBoundary
        projectId="project"
        form={agentForm}
        onFormChange={() => {}}
      />,
    );
    expect(html).toContain("No approval required");
    expect(html).toContain(
      "Runs without prior approval; the agent&#x27;s result is held for review by",
    );
    expect(html).toContain("before anything is written");

    // When approval IS required up front, there is nothing contradictory to
    // explain, so the extra sentence must not appear.
    const approvedForm = { ...agentForm, requiresApproval: true };
    const approvedHtml = renderToStaticMarkup(
      <ActionApprovalBoundary
        projectId="project"
        form={approvedForm}
        onFormChange={() => {}}
      />,
    );
    expect(approvedHtml).not.toContain("Runs without prior approval");

    // When the agent's result is not held for review at all, there is also
    // nothing to explain.
    const unreviewedForm = {
      ...agentForm,
      approvalPolicy: { review_agent_output: false },
    };
    const unreviewedHtml = renderToStaticMarkup(
      <ActionApprovalBoundary
        projectId="project"
        form={unreviewedForm}
        onFormChange={() => {}}
      />,
    );
    expect(unreviewedHtml).not.toContain("Runs without prior approval");
  });
});
