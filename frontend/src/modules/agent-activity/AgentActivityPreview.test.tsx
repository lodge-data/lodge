import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { AgentActivityPreview } from "./AgentActivityPreview";

describe("AgentActivityPreview", () => {
  it("renders a named collection with its total and readable values", () => {
    const markup = renderToStaticMarkup(
      <AgentActivityPreview
        preview={{
          kind: "table",
          label: "Contracts",
          rowCount: 3,
          columns: ["entity_type", "strategy", "hard_identifier_namespaces"],
          rows: [
            {
              entity_type: "person",
              strategy: "deterministic",
              hard_identifier_namespaces: ["roster_id", "registration_id"],
            },
          ],
        }}
      />,
    );

    expect(markup).toContain("Contracts");
    expect(markup).toContain("3 rows");
    expect(markup).toContain("person");
    expect(markup).toContain("deterministic");
    expect(markup).toContain("roster_id, registration_id");
    expect(markup).not.toContain("[object Object]");
  });
});
