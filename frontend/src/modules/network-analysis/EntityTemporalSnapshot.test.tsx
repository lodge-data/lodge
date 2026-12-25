import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { EntityTemporalSnapshotView } from "./EntityTemporalSnapshot";

const AS_OF_2024 = Date.UTC(2024, 6, 1) / 1000;

describe("EntityTemporalSnapshotView", () => {
  it("shows every temporal property value at the selected year", () => {
    const markup = renderToStaticMarkup(
      <EntityTemporalSnapshotView
        asOfEpochSeconds={AS_OF_2024}
        loading={false}
        error={null}
        snapshot={{
          entity_id: "entity-1",
          as_of: "2024-07-01T00:00:00Z",
          values: [
            {
              property_name: "role_history",
              value_type: "string",
              value: "athlete",
              observed_at: "2024-07-01T00:00:00Z",
              first_observed_at: "2021-07-01T00:00:00Z",
              last_observed_at: "2024-07-01T00:00:00Z",
              has_open_ended_interval: false,
              source_count: 1,
            },
            {
              property_name: "hometown_history",
              value_type: "string",
              value: "Madison, Wis.",
              observed_at: "2023-07-01T00:00:00Z",
              first_observed_at: "2021-07-01T00:00:00Z",
              last_observed_at: "2024-07-01T00:00:00Z",
              has_open_ended_interval: false,
              source_count: 1,
            },
          ],
        }}
      />,
    );

    expect(markup).toContain("Values in 2024");
    expect(markup).toContain(">role<");
    expect(markup).toContain("athlete");
    expect(markup).toContain(">hometown<");
    expect(markup).toContain("Madison, Wis.");
    expect(markup).toContain("from 2023");
  });

  it("renders nothing when the entity has no temporal properties", () => {
    const markup = renderToStaticMarkup(
      <EntityTemporalSnapshotView
        asOfEpochSeconds={AS_OF_2024}
        loading={false}
        error={null}
        snapshot={{
          entity_id: "entity-1",
          as_of: "2024-07-01T00:00:00Z",
          values: [],
        }}
      />,
    );

    expect(markup).toBe("");
  });
});
