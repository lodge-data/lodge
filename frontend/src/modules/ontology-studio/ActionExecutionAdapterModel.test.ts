import { describe, expect, it } from "vitest";

import {
  ACTION_EXECUTION_ADAPTERS,
  adapterConfigurationError,
  adapterConfigurationSummary,
} from "./ActionExecutionAdapterModel";

const BASE_FORM = {
  name: "dispatch",
  display_name: "Dispatch",
  parameterSchema: { type: "object" },
  inputs: [],
  allowedStates: [],
  resultingState: "",
  executionAdapter: "noop",
  adapterConfig: {},
  approvalPolicy: {},
  requiresApproval: true,
  allowAutoExecute: false,
  effects: [],
};

describe("action execution adapters", () => {
  it("exposes every execution adapter supported by the ontology backend", () => {
    expect(ACTION_EXECUTION_ADAPTERS.map((adapter) => adapter.value)).toEqual([
      "noop",
      "function",
      "agent_task",
      "notification",
      "email",
      "connector_write",
      "webhook",
      "media_comparison",
      "observation_identity_correction",
      "resource_task",
      "route_planning",
    ]);
  });

  it("requires a governed Function selection", () => {
    const form = { ...BASE_FORM, executionAdapter: "function" };
    expect(adapterConfigurationError(form)).toContain("Choose the Function");
    const configured = {
      ...form,
      adapterConfig: { function_id: "cccccccc-0000-4000-8000-000000000015" },
    };
    expect(adapterConfigurationError(configured)).toBeNull();
    expect(adapterConfigurationSummary(configured)).toContain("cccccccc");
  });

  it("requires a connection, record type and operation for connected-app writes", () => {
    const form = { ...BASE_FORM, executionAdapter: "connector_write" };
    expect(adapterConfigurationError(form)).toContain("Choose a connection");
    const withConnection = {
      ...form,
      adapterConfig: { connector_type: "quickbooks", connector_id: "c-1" },
    };
    expect(adapterConfigurationError(withConnection)).toContain("record type");
    const configured = {
      ...form,
      adapterConfig: {
        connector_type: "quickbooks",
        connector_id: "c-1",
        record_type: "Invoice",
        operation: "create",
      },
    };
    expect(adapterConfigurationError(configured)).toBeNull();
    expect(adapterConfigurationSummary(configured)).toBe("quickbooks create Invoice");
    expect(
      adapterConfigurationSummary(configured, { quickbooks: "QuickBooks Online" }),
    ).toBe("QuickBooks Online create Invoice");
  });

  it("requires explicit action inputs for route planning", () => {
    const form = {
      ...BASE_FORM,
      executionAdapter: "route_planning",
      adapterConfig: { profile: "delivery" },
    };
    expect(adapterConfigurationError(form)).toContain("resource IDs");
    expect(
      adapterConfigurationError({
        ...form,
        adapterConfig: {
          profile: "delivery",
          resource_entity_ids_parameter: "drivers",
          stop_entity_ids_parameter: "stops",
        },
      }),
    ).toBeNull();
  });
});
