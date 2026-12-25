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
  const [draft, setDraft] = useState(() => draftFromMappingConfig(config, "Players"));
  latest = draft;
  return (
    <TabularOntologyMappingEditor
      tableId="table"
      datatableName="Players"
      draft={draft}
      availableColumns={["id"]}
      candidateTargetMappings={[]}
      relationshipTargets={{
        projectId: "p1",
        linkTypes: [],
        foreign: [],
        projects: [],
        readableProjects: [],
        loading: false,
        error: null,
      }}
      onChange={setDraft}
    />
  );
}

function removedRowSelect(host: HTMLElement) {
  const label = Array.from(host.querySelectorAll("label")).find((entry) =>
    entry.textContent?.startsWith("When a source row is removed"),
  );
  const select = label?.querySelector("select");
  if (!select) throw new Error("Missing removed-row policy control");
  return select;
}

async function choose(select: HTMLSelectElement, value: string) {
  await act(async () => {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

describe("missing source row policy setting", () => {
  it("defaults to archive, saves keep, and omits key when returned to default", async () => {
    const { host } = await mount(
      <Harness config={{ identity_columns: ["id"], custom_option: "kept" }} />,
    );
    const select = removedRowSelect(host);
    expect(select.value).toBe("archive");
    expect(mappingConfigFromDraft(latest)).not.toHaveProperty("missing_source_row_policy");

    await choose(select, "keep");
    const saved = mappingConfigFromDraft(latest);
    expect(saved).toMatchObject({
      missing_source_row_policy: "keep",
      custom_option: "kept",
    });

    const reopened = await mount(<Harness config={saved} />);
    expect(removedRowSelect(reopened.host).value).toBe("keep");

    await choose(removedRowSelect(reopened.host), "archive");
    expect(mappingConfigFromDraft(latest)).not.toHaveProperty("missing_source_row_policy");
    expect(mappingConfigFromDraft(latest)).toMatchObject({ custom_option: "kept" });
  });

  it("preserves an unrecognized saved setting until explicitly changed", async () => {
    const { host } = await mount(
      <Harness
        config={{ identity_columns: ["id"], missing_source_row_policy: "future-policy" }}
      />,
    );
    expect(removedRowSelect(host).value).toBe("other");
    expect(mappingConfigFromDraft(latest)).toMatchObject({
      missing_source_row_policy: "future-policy",
    });
  });
});
