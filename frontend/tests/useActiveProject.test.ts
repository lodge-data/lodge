import { describe, expect, it } from "vitest";
import {
  resolveActiveProjectId,
  shouldLoadProjects,
  type Project,
} from "../src/hooks/useActiveProject";

const projects: Project[] = [
  { id: "project-a", name: "Project A" },
  { id: "project-b", name: "Project B" },
];

describe("resolveActiveProjectId", () => {
  it("does not expose stale localStorage ids before project validation", () => {
    expect(resolveActiveProjectId([], "stale-project")).toBeNull();
    expect(resolveActiveProjectId(projects, "stale-project")).toBeNull();
  });

  it("keeps a stored id only when it belongs to the loaded project list", () => {
    expect(resolveActiveProjectId(projects, "project-b")).toBe("project-b");
    expect(resolveActiveProjectId(projects, null)).toBeNull();
  });
});

describe("shouldLoadProjects", () => {
  it("skips project fetches before auth has produced a user", () => {
    expect(shouldLoadProjects(null)).toBe(false);
  });

  it("loads projects once an authenticated user exists", () => {
    expect(shouldLoadProjects({ is_admin: false })).toBe(true);
    expect(shouldLoadProjects({ is_admin: true })).toBe(true);
  });
});
