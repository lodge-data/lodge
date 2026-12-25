import { describe, expect, it } from "vitest";
import {
  materializeSchemaDefaults,
  normalizeSchema,
} from "../src/modules/admin/connectors/schemaValidation";
import type { ConnectorSchema } from "../src/api/types";

describe("schemaValidation", () => {
  const schema: ConnectorSchema = {
    type: "object",
    required: ["query"],
    properties: {
      query: { type: "string", title: "Query", default: "diabetes" },
      create_tables: {
        type: "boolean",
        title: "Create tables",
        default: true,
      },
      max_works: { type: "integer", title: "Maximum works", default: 50 },
    },
  };

  it("normalizes only values that are already present", () => {
    expect(normalizeSchema(schema, { query: "semaglutide" })).toEqual({
      query: "semaglutide",
    });
  });

  it("materializes schema defaults for deterministic saved pipeline settings", () => {
    expect(materializeSchemaDefaults(schema, { query: "semaglutide" })).toEqual({
      query: "semaglutide",
      create_tables: true,
      max_works: 50,
    });
  });
});
