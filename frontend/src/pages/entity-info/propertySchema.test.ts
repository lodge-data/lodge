import { describe, expect, it } from "vitest";

import { storedValueProblem, typeSchemaFor } from "./propertySchema";

describe("typeSchemaFor", () => {
  it("collects temporal properties and temporal geo coordinates", () => {
    const schema = typeSchemaFor(
      [
        {
          name: "vehicle",
          properties: [
            { name: "lat", type: "number" },
            { name: "lon", type: "number" },
            { name: "status", type: "string", temporal: true },
            { name: "footprint", type: "geometry", temporal: true },
            { name: "route", type: "json", temporal: true },
          ],
          extras: {
            geo_binding: {
              kind: "lat_lon",
              lat_property: "lat",
              lon_property: "lon",
              temporal: true,
            },
          },
        },
      ],
      "vehicle",
    );
    expect(schema && [...schema.temporal].sort()).toEqual(["lat", "lon", "status"]);
  });

  it("returns null for an unregistered type", () => {
    expect(typeSchemaFor([], "ghost")).toBeNull();
  });
});

describe("storedValueProblem", () => {
  it.each([
    [{ name: "n", type: "number" }, 3, null],
    [{ name: "n", type: "number" }, "3", "number_as_text"],
    [{ name: "n", type: "number" }, "three", "not_number"],
    [{ name: "n", type: "number", integer: true }, 2.5, "not_whole"],
    [{ name: "b", type: "boolean" }, "true", "not_boolean"],
    [{ name: "d", type: "date" }, "2024-03-15", null],
    [{ name: "d", type: "date" }, "03/15/2024", "not_date"],
    [{ name: "d", type: "date" }, "2024-02-30", "not_date"],
    [{ name: "d", type: "date" }, "2023-02-29", "not_date"],
    [{ name: "d", type: "date" }, "2024-02-29", null],
    [{ name: "d", type: "date" }, "2024-02-30T00:00:00Z", "not_date"],
    [{ name: "u", type: "url" }, "example.com", "not_url"],
    [{ name: "e", type: "enum", enum_values: ["a"] }, "b", "not_enum"],
    [{ name: "s", type: "string" }, 7, "not_text"],
    [{ name: "s", type: "string" }, null, null],
    [{ name: "s", type: "string" }, { stops: ["A"] }, "not_text"],
    [{ name: "j", type: "json" }, { stops: ["A"], geometry: null }, null],
    [{ name: "j", type: "json" }, [1, 2], null],
    [{ name: "j", type: "json" }, "text", null],
  ])("%j %j", (definition, value, expected) => {
    expect(storedValueProblem(definition, value)).toBe(expected);
  });
});
