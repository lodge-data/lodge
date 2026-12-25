// @vitest-environment jsdom
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { click, mount, query, type } from "@/components/ui/__tests__/mount";
import { TabularOntologyMappingEditor } from "./TabularOntologyMappingEditor";
import {
  blankMappingDraft,
  mappingConfigFromDraft,
  type TabularMappingDraft,
} from "./mappingDraft";

vi.mock("./AggregationChoiceCard", () => ({ AggregationChoiceCard: () => null }));
vi.mock("./IdentifierClaimsEditor", () => ({ IdentifierClaimsEditor: () => null }));

let latest: TabularMappingDraft;

function Harness() {
  const [draft, setDraft] = useState({
    ...blankMappingDraft("Players"),
    identity_columns: ["playerid"],
  });
  latest = draft;
  return (
    <TabularOntologyMappingEditor
      tableId="table"
      datatableName="Players"
      draft={draft}
      availableColumns={["playerid", "firstname"]}
      candidateTargetMappings={[]}
      relationshipTargets={{ projectId: "p1", linkTypes: [], foreign: [], projects: [], readableProjects: [], loading: false, error: null }}
      onChange={setDraft}
    />
  );
}

function button(host: HTMLElement, label: string) {
  const found = Array.from(host.querySelectorAll("button")).find(
    (element) => element.textContent?.trim() === label,
  );
  if (!found) throw new Error(`Missing button ${label}`);
  return found;
}

describe("mapping identity and properties", () => {
  it("maps an identity column as a property and preserves it when identity changes", async () => {
    const { host } = await mount(<Harness />);
    await click(button(host, "Add property"));

    const propertyColumn = query<HTMLSelectElement>(host, 'select option[value="playerid"]')
      .parentElement as HTMLSelectElement;
    expect(propertyColumn.value).toBe("playerid");
    const propertyName = query<HTMLInputElement>(host, 'input[placeholder="property_name"]');
    await type(propertyName, "court_metrics_player_id");

    const identity = Array.from(host.querySelectorAll("label")).find(
      (label) => label.textContent?.trim() === "playerid",
    )?.querySelector<HTMLInputElement>('input[type="checkbox"]');
    if (!identity) throw new Error("Missing player identity checkbox");
    await click(identity);
    await click(identity);

    expect(mappingConfigFromDraft(latest)).toMatchObject({
      identity_columns: ["playerid"],
      property_mappings: [
        { column: "playerid", property: "court_metrics_player_id", type: "string" },
      ],
    });
    expect(propertyColumn.value).toBe("playerid");
  });

  it("adds the identity column with the remaining source columns", async () => {
    const { host } = await mount(<Harness />);
    await click(button(host, "Add remaining"));
    expect(latest.property_mappings.map((entry) => entry.column)).toEqual([
      "playerid",
      "firstname",
    ]);
  });
});
