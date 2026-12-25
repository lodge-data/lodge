import { describe, expect, it } from "vitest";
import { publicRouteTable } from "./publicAppRoutes";
import {
  PUBLIC_EMBED_PROJECT,
  bodyWithProject,
  namedSourceProject,
} from "./publicAppSourceProject";

const SOURCE = "11111111-2222-4333-8444-555555555555";
const table = publicRouteTable([
  { method: "GET", path: "/ontology/effective", source_path: "/projects/{project_id}/ontology/effective" },
  { method: "GET", path: "/ontology/entities/page", source_path: "/ontology/entities/page" },
]);

describe("the source project a public read names", () => {
  it("reads it from the path of a path-routed route, and from the query otherwise", () => {
    expect(table.projectOf("GET", `/projects/${SOURCE}/ontology/effective`)).toBe(SOURCE);
    expect(table.projectOf("GET", "/ontology/entities/page")).toBeNull();
    expect(table.projectOf("GET", "/nowhere")).toBeNull();
    expect(namedSourceProject(table, "GET", "/ontology/entities/page", { project_id: SOURCE })).toBe(SOURCE);
    expect(
      namedSourceProject(table, "GET", `/projects/${SOURCE.toUpperCase()}/ontology/effective`, {}),
    ).toBe(SOURCE);
  });

  it("never names the app's own project", () => {
    for (const named of ["current", PUBLIC_EMBED_PROJECT, "x", 3, null, undefined]) {
      expect(
        namedSourceProject(table, "GET", "/ontology/entities/page", { project_id: named }),
      ).toBeNull();
    }
    expect(namedSourceProject(table, "GET", "/projects/current/ontology/effective", null)).toBeNull();
  });

  it("leaves a body that names a project id alone and replaces any other", () => {
    expect(bodyWithProject({ project_id: SOURCE, a: 1 })).toEqual({ project_id: SOURCE, a: 1 });
    expect(bodyWithProject({ project_id: "current", a: 1 })).toEqual({
      project_id: PUBLIC_EMBED_PROJECT,
      a: 1,
    });
    expect(bodyWithProject({ a: 1 })).toEqual({ a: 1 });
    expect(bodyWithProject(null)).toBeNull();
    expect(bodyWithProject([1])).toEqual([1]);
  });
});
