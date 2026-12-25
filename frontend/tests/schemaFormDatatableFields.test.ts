import { describe, expect, it } from "vitest";

import {
  isDataTableIdReferenceField,
} from "../src/modules/admin/connectors/schemaFieldKinds";
import type { ConnectorFieldSchema } from "../src/api/types";

function stringField(
  overrides: Partial<ConnectorFieldSchema> = {},
): ConnectorFieldSchema {
  return { type: "string", ...overrides };
}

describe("SchemaForm DataTable field detection", () => {
  it("renders true DataTable references as DataTable selectors", () => {
    expect(
      isDataTableIdReferenceField(
        "seed_datatable_id",
        stringField({
          title: "Seed DataTable ID",
          description: "UUID of an existing Lodge DataTable.",
        }),
      ),
    ).toBe(true);

    expect(
      isDataTableIdReferenceField(
        "source_data_table_id",
        stringField({ format: "uuid" }),
      ),
    ).toBe(true);
  });

  it("keeps output table display names as text fields", () => {
    expect(
      isDataTableIdReferenceField(
        "output_table_name",
        stringField({
          title: "Output DataTable name",
          description:
            "Display name for the DataTable this connector materializes. Items upsert by (stream, item_id).",
        }),
      ),
    ).toBe(false);
  });
});
