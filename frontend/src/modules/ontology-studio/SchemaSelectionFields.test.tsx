import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { CompletenessAsset } from "@/modules/admin/ontologyCompleteness/types";
import { TargetPropertyField } from "@/modules/admin/entityTypes/TargetPropertyField";
import { ResolutionIdentifierFields } from "./ResolutionSetupDialog";
import { AutomationInputBindings } from "./RuleBindingFields";
import { PropertyTriggerField } from "./RulePropertyTriggerField";
import { DataTableStep } from "./StartExtractionSteps";
import { schemaOptions } from "./schemaSelectionOptions";

describe("clerky schema selection fields", () => {
  it("builds resolution choices from declared properties and preserves legacy selections", () => {
    expect(
      schemaOptions(["team_name", "league_team_id"], ["legacy_id"]),
    ).toEqual([
      { value: "league_team_id", label: "league_team_id" },
      { value: "legacy_id", label: "legacy_id (not in current schema)" },
      { value: "team_name", label: "team_name" },
    ]);
  });

  it("includes source identity columns such as gameid in resolution choices", () => {
    expect(
      schemaOptions(
        ["game_date", "gameid", "court_metrics_game_id"],
        ["game_date"],
      ),
    ).toEqual([
      { value: "court_metrics_game_id", label: "court_metrics_game_id" },
      { value: "game_date", label: "game_date" },
      { value: "gameid", label: "gameid" },
    ]);
  });

  it("renders resolution identifiers as schema-backed multi-selects", () => {
    const markup = renderToStaticMarkup(
      <ResolutionIdentifierFields
        options={schemaOptions(["team_name", "league_team_id"], [])}
        hardIdentifiers={["league_team_id"]}
        weakIdentifiers={[]}
        onHardIdentifiersChange={vi.fn()}
        onWeakIdentifiersChange={vi.fn()}
      />,
    );

    expect(markup).toContain('aria-label="Select exact identifier properties"');
    expect(markup).toContain(
      'aria-label="Select supporting identifier properties"',
    );
    expect(markup).not.toContain('placeholder="league_team_id');
  });

  it("renders a property trigger select and disables it when the schema is empty", () => {
    const available = renderToStaticMarkup(
      <PropertyTriggerField
        properties={[{ value: "status", label: "Status" }]}
        value="status"
        onChange={vi.fn()}
      />,
    );
    const empty = renderToStaticMarkup(
      <PropertyTriggerField properties={[]} value="" onChange={vi.fn()} />,
    );

    expect(available).toContain('<option value="status" selected="">Status</option>');
    expect(available).not.toContain('type="text"');
    expect(empty).toContain("No properties declared");
    expect(empty).toContain("disabled");
  });

  it("never falls back to free text for a pipeline property binding", () => {
    const markup = renderToStaticMarkup(
      <AutomationInputBindings
        inputs={[
          {
            name: "recipient",
            label: "Recipient",
            type: "string",
            required: true,
            description: "",
          },
        ]}
        bindings={{ recipient: { property: "" } }}
        targetType={null}
        triggerKind="property_changed"
        onChange={vi.fn()}
      />,
    );

    expect(markup).toContain("No properties declared");
    expect(markup).not.toContain("Object property name");
    expect(markup).not.toContain('type="text"');
  });

  it("never falls back to free text for an operation target field", () => {
    const markup = renderToStaticMarkup(
      <TargetPropertyField
        label="Save to field"
        value=""
        targetProperties={[]}
        onChange={vi.fn()}
      />,
    );

    expect(markup).toContain("No fields");
    expect(markup).toContain("disabled");
    expect(markup).not.toContain('type="text"');
  });

  it("renders table choice as a select", () => {
    const table = {
      asset_id: "table-1",
      name: "Games",
      asset_kind: "datatable",
      mapping_count: 2,
    } as CompletenessAsset;
    const markup = renderToStaticMarkup(
      <DataTableStep tables={[table]} value="table-1" onChange={vi.fn()} />,
    );

    expect(markup).toContain('aria-label="Table"');
    expect(markup).toContain('<option value="table-1" selected="">');
    expect(markup).not.toContain('type="radio"');
  });
});
