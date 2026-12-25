import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { EntityDetailPanel } from "./EntityDetailPanel";
import { NetworkPaneViewModeContext } from "./paneViewModeContext";
import type { EntityDetail } from "./types";

function entity(overrides: Partial<EntityDetail> = {}): EntityDetail {
  return {
    id: "entity-1",
    detail_status: "hydrated",
    entity_type: "land_bay",
    entity_type_display_name: "Land Bay",
    entity_type_icon: "layers",
    entity_type_color: "#5b8a72",
    canonical_name: "Land Bay B",
    aliases: ["Land Bay B"],
    properties: { acreage: 412, zoning: "M-1" },
    mention_count: 3,
    source_documents: [],
    context_summary: "",
    metrics: {},
    relationships: [],
    ...overrides,
  };
}

function render(detail: EntityDetail | null, { loading = false } = {}): string {
  return renderToStaticMarkup(
    <NetworkPaneViewModeContext.Provider value="geographic">
      <EntityDetailPanel
        entity={detail}
        projectId={null}
        loading={loading}
        onClose={() => undefined}
        onNavigate={() => undefined}
      />
    </NetworkPaneViewModeContext.Provider>,
  );
}

function count(markup: string, text: string): number {
  return markup.split(text).length - 1;
}

describe("EntityDetailPanel", () => {
  it("names the entity's type with its registry name in the header", () => {
    const markup = render(entity());

    expect(markup).toContain('data-testid="entity-detail-type"');
    expect(markup).toContain("Land Bay");
    expect(markup).toContain("color:#5b8a72");
  });

  it("reads an undeclared type key as words", () => {
    const markup = render(
      entity({ entity_type_display_name: null, entity_type_icon: null, entity_type_color: null }),
    );

    expect(markup).toContain("land bay");
  });

  it("shows every property under one Details section", () => {
    const markup = render(entity());

    expect(count(markup, ">Details<")).toBe(1);
    expect(markup).toContain("M-1");
    expect(markup).toContain("412");
  });

  it("holds a place for links while the full read is out", () => {
    expect(render(entity({ detail_status: "summary" }))).toContain(
      'data-testid="entity-links-pending"',
    );
    expect(render(entity())).not.toContain('data-testid="entity-links-pending"');
  });

  it("loads without a placeholder type", () => {
    const markup = render(null, { loading: true });

    expect(markup).not.toContain(">Item<");
  });
});
