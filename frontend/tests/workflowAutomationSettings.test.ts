import { describe, expect, it } from "vitest";

import {
  coerceSettingValue,
  coerceStructuredSettingValue,
  configWithDraftSettings,
  nodeConfigSettingsWithDefaults,
  pruneUnsetSettings,
  settingsFields,
  settingsWithDefaults,
  validateSettingTypes,
  validateRequiredSettings,
} from "@/modules/research-agent/workspaces/WorkflowAutomationSettingsModel";

describe("pipeline operation settings", () => {
  it("builds fields from generated JSON schema properties", () => {
    expect(
      settingsFields({
        type: "object",
        required: ["period", "includeDraft"],
        properties: {
          period: {
            type: "string",
            title: "Reporting period",
            description: "Month or quarter to report",
            enum: ["Q1", "Q2"],
            default: "Q1",
          },
          includeDraft: { type: "boolean" },
          ignoredEnumValue: { enum: ["valid", 42, null] },
        },
      }),
    ).toEqual([
      {
        name: "period",
        type: "string",
        title: "Reporting period",
        description: "Month or quarter to report",
        enumValues: ["Q1", "Q2"],
        required: true,
        defaultValue: "Q1",
        children: [],
        presentation: {},
      },
      {
        name: "includeDraft",
        type: "boolean",
        title: null,
        description: null,
        enumValues: [],
        required: true,
        defaultValue: undefined,
        children: [],
        presentation: {},
      },
      {
        name: "ignoredEnumValue",
        type: "string",
        title: null,
        description: null,
        enumValues: ["valid"],
        required: false,
        defaultValue: undefined,
        children: [],
        presentation: {},
      },
    ]);
  });

  it("merges schema defaults without overwriting saved node settings", () => {
    const fields = settingsFields({
      properties: {
        period: { type: "string", default: "Q1" },
        threshold: { type: "number", default: 0.95 },
      },
    });

    expect(
      settingsWithDefaults(
        {
          config: {
            settings: {
              period: "Q4",
            },
          },
        },
        fields,
      ),
    ).toEqual({
      period: "Q4",
      threshold: 0.95,
    });
  });

  it("validates required generated settings before saving", () => {
    const fields = settingsFields({
      required: ["period", "threshold"],
      properties: {
        period: { type: "string", title: "Reporting period" },
        threshold: { type: "number" },
      },
    });

    expect(validateRequiredSettings(fields, { period: "", threshold: null })).toBe(
      "Required settings missing: Reporting period, threshold",
    );
    expect(validateRequiredSettings(fields, { period: "Q1", threshold: 0 })).toBeNull();
  });

  it("prunes unset settings and preserves explicit false or zero values", () => {
    expect(
      pruneUnsetSettings({
        blank: "",
        missing: null,
        absent: undefined,
        includeDraft: false,
        threshold: 0,
      }),
    ).toEqual({
      includeDraft: false,
      threshold: 0,
    });
  });

  it("coerces numeric settings from form input without hiding invalid input", () => {
    expect(coerceSettingValue("42", { type: "integer" })).toBe(42);
    expect(coerceSettingValue("3.5", { type: "number" })).toBe(3.5);
    expect(coerceSettingValue("", { type: "number" })).toBe("");
    expect(coerceSettingValue("not-a-number", { type: "number" })).toBe("not-a-number");
  });

  it("stores connector node schema fields inside connector_config", () => {
    const fields = settingsFields({
      properties: {
        symbols: { type: "array", default: ["BTC"] },
        options: { type: "object" },
      },
    });
    const currentConfig = {
      connector_id: "connector-1",
      connector_type: "coingecko",
      connector_config: {
        symbols: ["ETH"],
      },
    };

    expect(
      nodeConfigSettingsWithDefaults(currentConfig, fields, "connector_config"),
    ).toEqual({
      symbols: ["ETH"],
    });
    expect(
      configWithDraftSettings(
        currentConfig,
        fields,
        {
          symbols: ["BTC", "SOL"],
          options: { currency: "usd" },
        },
        "connector_config",
      ),
    ).toEqual({
      connector_id: "connector-1",
      connector_type: "coingecko",
      connector_config: {
        symbols: ["BTC", "SOL"],
        options: { currency: "usd" },
      },
    });
  });

  it("stores prebuilt writeback node settings at top-level config", () => {
    const fields = settingsFields({
      required: ["template_id"],
      properties: {
        template_id: { type: "string", title: "Document template" },
        output_name_template: { type: "string", title: "Output name" },
        review_required: { type: "boolean", default: true },
      },
    });
    const currentConfig = {
      template_id: "template-old",
      upstream_node_key: "compile_report",
      review_required: false,
    };

    expect(nodeConfigSettingsWithDefaults(currentConfig, fields, null)).toEqual({
      template_id: "template-old",
      upstream_node_key: "compile_report",
      review_required: false,
    });
    expect(
      configWithDraftSettings(
        currentConfig,
        fields,
        {
          template_id: "template-new",
          output_name_template: "Audit {{ title }}",
          review_required: true,
        },
        null,
      ),
    ).toEqual({
      upstream_node_key: "compile_report",
      template_id: "template-new",
      output_name_template: "Audit {{ title }}",
      review_required: true,
    });
  });

  it("validates structured schema values instead of saving text as strings", () => {
    const fields = settingsFields({
      properties: {
        symbols: { type: "array", title: "Symbols" },
        options: { type: "object", title: "Options" },
      },
    });

    expect(coerceStructuredSettingValue("BTC\nETH", { type: "array" })).toEqual([
      "BTC",
      "ETH",
    ]);
    expect(coerceStructuredSettingValue("currency=usd", { type: "object" })).toEqual({
      currency: "usd",
    });
    expect(coerceStructuredSettingValue("", { type: "array" })).toBe("");
    expect(validateSettingTypes(fields, { symbols: "not-json" })).toBe(
      "Symbols must be a list",
    );
    expect(validateSettingTypes(fields, { symbols: [], options: {} })).toBeNull();
  });

  it("validates scalar schema values before saving generated forms", () => {
    const fields = settingsFields({
      properties: {
        count: { type: "integer", title: "Count" },
        threshold: { type: "number", title: "Threshold" },
        enabled: { type: "boolean", title: "Enabled" },
        label: { type: "string", title: "Label" },
      },
    });

    expect(
      validateSettingTypes(fields, {
        count: "1",
        threshold: 0.5,
        enabled: true,
        label: "Audit",
      }),
    ).toBe("Count must be an integer");
    expect(
      validateSettingTypes(fields, {
        count: 1,
        threshold: "0.5",
        enabled: true,
        label: "Audit",
      }),
    ).toBe("Threshold must be a number");
    expect(
      validateSettingTypes(fields, {
        count: 1,
        threshold: 0.5,
        enabled: "true",
        label: "Audit",
      }),
    ).toBe("Enabled must be true or false");
    expect(
      validateSettingTypes(fields, {
        count: 1,
        threshold: 0.5,
        enabled: true,
        label: 42,
      }),
    ).toBe("Label must be text");
    expect(
      validateSettingTypes(fields, {
        count: 1,
        threshold: 0.5,
        enabled: false,
        label: "Audit",
      }),
    ).toBeNull();
  });

  it("discovers nested object fields for generated forms", () => {
    expect(
      settingsFields({
        properties: {
          filters: {
            type: "object",
            title: "Filters",
            properties: {
              region: { type: "string", title: "Region" },
            },
          },
        },
      })[0],
    ).toMatchObject({
      name: "filters",
      type: "object",
      title: "Filters",
      children: [
        {
          name: "region",
          type: "string",
          title: "Region",
        },
      ],
    });
  });

  it("validates nested object schema values before saving generated forms", () => {
    const fields = settingsFields({
      properties: {
        filters: {
          type: "object",
          title: "Filters",
          properties: {
            threshold: { type: "number", title: "Threshold" },
          },
        },
      },
    });

    expect(
      validateSettingTypes(fields, {
        filters: {
          threshold: "0.95",
        },
      }),
    ).toBe("Threshold must be a number");
    expect(
      validateSettingTypes(fields, {
        filters: {
          threshold: 0.95,
        },
      }),
    ).toBeNull();
  });

  it("validates required nested object fields before saving generated forms", () => {
    const fields = settingsFields({
      properties: {
        filters: {
          type: "object",
          title: "Filters",
          required: ["region"],
          properties: {
            region: { type: "string", title: "Region" },
          },
        },
      },
    });

    expect(validateRequiredSettings(fields, { filters: {} })).toBe(
      "Required settings missing: Region",
    );
    expect(validateRequiredSettings(fields, { filters: { region: "Midwest" } })).toBeNull();
  });
});
