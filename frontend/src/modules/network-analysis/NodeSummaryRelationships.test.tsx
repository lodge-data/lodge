import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { NodeSummaryRelationships } from "./NodeSummaryRelationships";
import type { EntityDetail } from "./entity-types";

const RELATIONSHIPS: EntityDetail["relationships"] = [
  {
    id: "relationship-1",
    direction: "outgoing",
    relationship_type: "powers",
    entity_id: "motor-1",
    entity_name: "Left traction motor",
    entity_type: "motor",
  },
];

describe("NodeSummaryRelationships", () => {
  it("renders governed relationship names and a spatial navigation action", () => {
    const html = renderToStaticMarkup(
      <NodeSummaryRelationships
        relationships={RELATIONSHIPS}
        onNavigate={() => {}}
      />,
    );

    expect(html).toContain("Connections");
    expect(html).toContain("Left traction motor");
    expect(html).toContain("powers");
    expect(html).toContain("node-summary-relationship");
    expect(html).toContain("<button");
  });

  it("stays non-interactive when the host cannot navigate", () => {
    const html = renderToStaticMarkup(
      <NodeSummaryRelationships relationships={RELATIONSHIPS} />,
    );
    expect(html).not.toContain("<button");
  });
});
