import { describe, expect, it } from "vitest";
import { ApiRequestError } from "@/api/client";
import { typeSchemaFor } from "@/pages/entity-info/propertySchema";
import {
  createErrorMessage,
  existingItemId,
  fieldProblem,
  fieldValue,
  itemProperties,
} from "./newItemModel";

const property = (type: string) => ({ name: "x", type });

describe("fieldValue", () => {
  it("writes a latitude and longitude as a point, longitude first", () => {
    expect(fieldValue(property("geometry"), "43.07, -89.4")).toBe(
      "POINT (-89.4 43.07)",
    );
    expect(fieldValue(property("geometry"), "POINT (1 2)")).toBe("POINT (1 2)");
  });

  it("keeps a number exactly as typed for the server to check", () => {
    expect(fieldValue(property("number"), " 0.10 ")).toBe("0.10");
  });
});

describe("fieldProblem", () => {
  it("finds broken JSON and places that cannot exist", () => {
    expect(fieldProblem(property("json"), '{"a":')).toBe("json");
    expect(fieldProblem(property("json"), '{"a": 1}')).toBeNull();
    expect(fieldProblem(property("geometry"), "-89.4, 243")).toBe("place");
    expect(fieldProblem(property("geometry"), "")).toBeNull();
  });
});

it("leaves blanks out and dates the details that change over time", () => {
  const schema = typeSchemaFor(
    [
      {
        name: "person",
        properties: [
          { name: "town", type: "string" },
          { name: "job", type: "string", temporal: true },
          { name: "age", type: "number" },
        ],
      },
    ],
    "person",
  )!;
  expect(
    itemProperties(schema, {
      town: { value: "Madison", since: "" },
      job: { value: "Pilot", since: "2020-01-01" },
      age: { value: " ", since: "" },
    }),
  ).toEqual({
    town: "Madison",
    job: { value: "Pilot", valid_from: "2020-01-01" },
  });
});

it("names the existing item only when the server does", () => {
  const refused = (entity_ids: string[]) =>
    new ApiRequestError({
      status: 409,
      message: "Conflict",
      rawDetail: { message: "taken", entity_ids },
    });
  expect(existingItemId(refused(["one"]))).toBe("one");
  expect(existingItemId(refused([]))).toBeNull();
  expect(createErrorMessage(refused([]))).toContain("already exists");
});
