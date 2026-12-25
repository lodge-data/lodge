// @vitest-environment jsdom
import { act, useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { mount } from "@/components/ui/__tests__/mount";
import { TabularOntologyMappingEditor } from "./TabularOntologyMappingEditor";
import {
  draftFromMappingConfig,
  mappingConfigFromDraft,
  type TabularMappingDraft,
} from "./mappingDraft";

vi.mock("./AggregationChoiceCard", () => ({ AggregationChoiceCard: () => null }));
vi.mock("./IdentifierClaimsEditor", () => ({ IdentifierClaimsEditor: () => null }));

let latest: TabularMappingDraft;
function Harness({ config }: { config: Record<string, unknown> }) {
  const [draft, setDraft] = useState(() => draftFromMappingConfig(config, "People"));
  latest = draft;
  return (
    <TabularOntologyMappingEditor
      tableId="table"
      datatableName="People"
      draft={draft}
      availableColumns={["id"]}
      candidateTargetMappings={[]}
      relationshipTargets={{ projectId: "p1", linkTypes: [], foreign: [], projects: [], readableProjects: [], loading: false, error: null }}
      onChange={setDraft}
    />
  );
}

function evidenceSelect(host: HTMLElement) {
  const label = Array.from(host.querySelectorAll("label")).find((entry) =>
    entry.textContent?.startsWith("Source evidence"),
  );
  const select = label?.querySelector("select");
  if (!select) throw new Error("Missing source evidence control");
  return select;
}

async function choose(select: HTMLSelectElement, value: string) {
  await act(async () => {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

describe("source evidence setting", () => {
  it("selects row evidence and retains it across save and edit", async () => {
    const { host } = await mount(<Harness config={{ identity_columns: ["id"], custom_option: "kept" }} />);
    const select = evidenceSelect(host);
    expect(select.value).toBe("");
    expect(mappingConfigFromDraft(latest)).not.toHaveProperty("property_provenance_mode");
    await choose(select, "row");
    const saved = mappingConfigFromDraft(latest);
    expect(saved).toMatchObject({ property_provenance_mode: "row", custom_option: "kept" });

    const reopened = await mount(<Harness config={saved} />);
    expect(evidenceSelect(reopened.host).value).toBe("row");
    expect(mappingConfigFromDraft(latest)).toMatchObject({ property_provenance_mode: "row", custom_option: "kept" });
    await choose(evidenceSelect(reopened.host), "property");
    expect(mappingConfigFromDraft(latest)).toMatchObject({ property_provenance_mode: "property", custom_option: "kept" });
    await choose(evidenceSelect(reopened.host), "");
    expect(mappingConfigFromDraft(latest)).not.toHaveProperty("property_provenance_mode");
    expect(mappingConfigFromDraft(latest)).toMatchObject({ custom_option: "kept" });
  });

  it("preserves an unrecognized saved setting until explicitly changed", async () => {
    const { host } = await mount(<Harness config={{ identity_columns: ["id"], property_provenance_mode: "future-mode" }} />);
    expect(evidenceSelect(host).value).toBe("other");
    expect(mappingConfigFromDraft(latest)).toMatchObject({ property_provenance_mode: "future-mode" });
  });
});
