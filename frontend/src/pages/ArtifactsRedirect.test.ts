import { describe, expect, it } from "vitest";
import {
  DEFAULT_AUTHENTICATED_PROJECT_SUFFIX,
  projectScopedPath,
} from "./projectScopedPath";

describe("projectScopedPath", () => {
  it("opens the active project's home from the default authenticated entry", () => {
    expect(
      projectScopedPath(
        "project-1",
        DEFAULT_AUTHENTICATED_PROJECT_SUFFIX,
        "",
      ),
    ).toBe("/projects/project-1/home");
  });

  it("preserves query parameters for explicit project-scoped redirects", () => {
    expect(
      projectScopedPath(
        "project-1",
        "/research",
        "?conversation=conversation-1",
      ),
    ).toBe("/projects/project-1/research?conversation=conversation-1");
  });
});
