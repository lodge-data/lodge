import { describe, expect, it } from "vitest";
import { dataTablePreviewForLocator } from "./provenancePreviews";

describe("dataTablePreviewForLocator", () => {
  it("formats focused datatable rows without internal row ids", () => {
    const preview = dataTablePreviewForLocator(
      {
        table: "Authors",
        columns: ["row_key", "name", "affiliation", "mapping_id", "score"],
        rows: [
          {
            row_key: "hidden",
            name: "N. V. Naryzhnaya",
            affiliation: "RAS",
            mapping_id: "hidden",
            score: 1,
          },
        ],
        total_rows: 10,
      },
      { row_key: "cccccccc-0000-4000-8000-000000000003" },
    );

    expect(preview).toEqual({
      label: "Row cccccccc",
      columns: ["name", "affiliation", "score"],
      rows: [
        {
          key: "N. V. Naryzhnaya",
          values: ["N. V. Naryzhnaya", "RAS", "1"],
        },
      ],
    });
  });

  it("returns null when the backend has no matching focused rows", () => {
    expect(
      dataTablePreviewForLocator(
        { table: "Authors", columns: ["name"], rows: [], total_rows: 0 },
        { row_ids: [4] },
      ),
    ).toBeNull();
  });
});
