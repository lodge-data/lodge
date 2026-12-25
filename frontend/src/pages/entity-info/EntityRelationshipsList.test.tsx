import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import type { EntityDetail } from "@/modules/network-analysis/types";
import { EntityRelationshipsList } from "./EntityRelationshipsList";
import { groupRelationshipRows, mergeRelationshipRows } from "./entityRelationshipsListModel";

vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => async () => true,
}));

function relationship(index: number): EntityDetail["relationships"][number] {
  return {
    id: `rel-${index}`,
    entity_id: `entity-${index}`,
    entity_name: `Opponent ${index}`,
    relationship_type: "game_involves_team",
    direction: "incoming",
  } as EntityDetail["relationships"][number];
}

function markup(
  count: number,
  total: number,
  hasMore = count < total,
  overrides: Partial<EntityDetail["relationships"][number]> = {},
  projectId: string | undefined = "11111111-1111-4111-8111-111111111111",
) {
  return renderToStaticMarkup(
    <MemoryRouter>
      <EntityRelationshipsList
        projectId={projectId}
        entityId="22222222-2222-4222-8222-222222222222"
        currentEntityName="Ridgeview Mustangs"
        relationships={Array.from({ length: count }, (_, i) => ({
          ...relationship(i),
          ...overrides,
        }))}
        total={total}
        consumed={count}
        hasMore={hasMore}
        onSaved={() => {}}
      />
    </MemoryRouter>,
  );
}

describe("EntityRelationshipsList", () => {
  it("offers the rest when the tab counts more than the first page holds", () => {
    const html = markup(40, 377);
    expect(html).toContain("Load more");
    expect(html).toContain("40 of 377");
  });

  it("says nothing about more when every relationship is shown", () => {
    const html = markup(12, 12);
    expect(html).not.toContain("Load more");
  });

  it("keeps direction and navigation without repeating the current entity", () => {
    const html = markup(1, 1);
    expect(html).toContain("Incoming");
    expect(html).toContain("game involves team");
    expect(html).toContain(
      'href="/projects/11111111-1111-4111-8111-111111111111/entities/entity-0"',
    );
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain("Ridgeview Mustangs");
    expect(html).not.toContain("No validity dates");
  });

  it("labels outgoing and unknown directions explicitly", () => {
    expect(markup(1, 1, false, { direction: "outgoing" })).toContain("Outgoing");
    expect(markup(1, 1, false, { direction: "unknown" })).toContain(
      "Direction unavailable",
    );
  });

  it("keeps dated validity and its editing action visible to the reader", () => {
    const html = markup(1, 1, false, { valid_from: "2026-01-01T12:00:00Z" });
    expect(html).toContain("Valid from");
    expect(html).toContain('aria-label="Edit relationship validity"');
  });

  it("escapes complete entity names instead of truncating them", () => {
    const name = "<script>alert('x')</script> & " + "Long name ".repeat(40);
    const html = markup(1, 1, false, { entity_name: name });
    expect(html).toContain("&lt;script&gt;");
    expect(html).toContain("Long name ".repeat(40));
    expect(html).not.toContain("<script>");
  });

  it("omits navigation and editing when there is no project context", () => {
    const html = markup(1, 1, false, {}, "");
    expect(html).toContain("Opponent 0");
    expect(html).not.toContain("href=");
    expect(html).not.toContain("Edit relationship validity");
  });

  it("opens a record in another project from that project", () => {
    const other = "33333333-3333-4333-8333-333333333333";
    const html = markup(1, 1, false, { entity_project_id: other });
    expect(html).toContain(`href="/projects/${other}/entities/entity-0"`);
  });

  it("offers removal only for links a person added by hand", () => {
    expect(markup(1, 1, false)).not.toContain('aria-label="Remove this link"');
    expect(markup(1, 1, false, { review_status: "manual_asserted" })).toContain(
      'aria-label="Remove this link"',
    );
    expect(
      markup(1, 1, false, {
        lineage: {
          projection_run_id: null,
          projector_id: "manual_graph_fact_assertion",
          write_scope: null,
        },
      }),
    ).toContain('aria-label="Remove this link"');
  });

  it("shows one program link for two records with the same endpoint", () => {
    const html = markup(2, 2, false, { entity_id: "same-program" });
    expect(html.match(/href="/g)).toHaveLength(1);
    expect(html).toContain("2 records");
  });

  it("groups later evidence while preserving distinct directions, intervals, types and projects", () => {
    const first = relationship(1);
    const second = { ...first, id: "second" };
    const rows = mergeRelationshipRows([first], [
      second,
      { ...second, id: "reversed", direction: "outgoing" },
      { ...second, id: "dated", valid_from: "2026-01-01" },
      { ...second, id: "another-type", relationship_type: "represents" },
      { ...second, id: "foreign", entity_project_id: "another-project" },
    ]);
    const groups = [...groupRelationshipRows(rows, "local").values()];
    expect(groups).toHaveLength(5);
    expect(groups[0]).toEqual([first, second]);
  });

  it("drops rows a later page repeats", () => {
    // The server pages over canonical rows and drops any it cannot hydrate,
    // so a page can overlap the one before it.
    const merged = mergeRelationshipRows(
      [relationship(1), relationship(2)],
      [relationship(2), relationship(3)],
    );
    expect(merged.map((row) => row.id)).toEqual(["rel-1", "rel-2", "rel-3"]);
  });
});
