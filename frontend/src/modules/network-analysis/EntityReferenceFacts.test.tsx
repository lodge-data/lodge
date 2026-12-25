import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { EntityReferenceFacts } from "./EntityReferenceFacts";
import type { EntityDetail } from "./types";

const ENTITY = { id: "entity-1" } as EntityDetail;
const FACTS: readonly [string, unknown][] = [
  ["material", "fabric"],
  ["seats", 3],
];

describe("EntityReferenceFacts", () => {
  it("keeps reference properties collapsed in relational view", () => {
    const markup = renderToStaticMarkup(
      <EntityReferenceFacts
        facts={FACTS}
        entity={ENTITY}
        projectId={null}
        citationsByProperty={null}
      />,
    );

    expect(markup).toContain("<details");
    expect(markup).toContain("Reference details");
  });
});
