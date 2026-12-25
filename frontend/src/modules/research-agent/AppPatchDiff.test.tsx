import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AppPatchDiff, type AppPatchChanges } from "./AppPatchDiff";

function changes(overrides: Partial<AppPatchChanges> = {}): AppPatchChanges {
  return {
    file_count: 1,
    added: 1,
    removed: 1,
    files: [
      {
        path: "src/App.tsx",
        status: "modified",
        added: 1,
        removed: 1,
        hunks: [
          {
            old_start: 1,
            new_start: 1,
            lines: [
              { kind: "context", text: "const a = 1;", old: 1, new: 1 },
              { kind: "remove", text: "const b = 2;", old: 2, new: null },
              { kind: "add", text: "const b = 3;", old: null, new: 2 },
            ],
          },
        ],
      },
    ],
    ...overrides,
  };
}

describe("AppPatchDiff", () => {
  it("renders both sides of a changed line with their own line numbers", () => {
    const markup = renderToStaticMarkup(<AppPatchDiff changes={changes()} />);

    expect(markup).toContain("const b = 2;");
    expect(markup).toContain("const b = 3;");
    expect(markup).toContain("src/App.tsx");
    expect(markup).toContain("1 file changed");
  });

  it("expands a small patch on arrival so it reads without a click", () => {
    const markup = renderToStaticMarkup(<AppPatchDiff changes={changes()} />);

    expect(markup).toContain('aria-expanded="true"');
    expect(markup).toContain("const b = 3;");
  });

  it("collapses a sweeping patch so it cannot bury the conversation", () => {
    const many = Array.from({ length: 8 }, (_, index) => ({
      path: `src/File${index}.tsx`,
      status: "modified" as const,
      added: 1,
      removed: 0,
      hunks: [
        {
          old_start: 1,
          new_start: 1,
          lines: [{ kind: "add" as const, text: "x", old: null, new: 1 }],
        },
      ],
    }));

    const markup = renderToStaticMarkup(
      <AppPatchDiff changes={changes({ files: many, file_count: 8, added: 8 })} />,
    );

    expect(markup).toContain('aria-expanded="false"');
    expect(markup).toContain("8 files changed");
  });

  it("renders nothing when a write changed no file contents", () => {
    const markup = renderToStaticMarkup(
      <AppPatchDiff changes={changes({ files: [], file_count: 0, added: 0, removed: 0 })} />,
    );

    expect(markup).toBe("");
  });

  it("says how many files it is not showing rather than dropping them silently", () => {
    const markup = renderToStaticMarkup(
      <AppPatchDiff changes={changes({ files_omitted: 7, file_count: 8 })} />,
    );

    expect(markup).toContain("7 more files changed");
  });

  it("surfaces a withheld body instead of rendering an empty file section", () => {
    const markup = renderToStaticMarkup(
      <AppPatchDiff
        changes={changes({
          files: [
            {
              path: "bundle.js",
              status: "modified",
              added: 1,
              removed: 1,
              hunks: [],
              body_omitted: "This file has no line structure to diff.",
            },
          ],
        })}
      />,
    );

    expect(markup).toContain("no line structure to diff");
  });

  it("gives the first hunk a header too, so a body opening mid-file says where", () => {
    const markup = renderToStaticMarkup(
      <AppPatchDiff
        changes={changes({
          files: [
            {
              path: "a.ts",
              status: "modified",
              added: 1,
              removed: 0,
              hunks: [
                {
                  old_start: 400,
                  new_start: 400,
                  lines: [{ kind: "add", text: "late", old: null, new: 400 }],
                },
              ],
            },
          ],
        })}
      />,
    );

    expect(markup).toContain("@@ -400 +400 @@");
  });

  it("renders no body panel for a file with neither hunks nor an explanation", () => {
    const markup = renderToStaticMarkup(
      <AppPatchDiff
        changes={changes({
          files: [
            { path: "a.ts", status: "modified", added: 0, removed: 0, hunks: [] },
          ],
        })}
      />,
    );

    expect(markup).toContain("a.ts");
    expect(markup).not.toContain("bg-background");
  });

  it("marks a hunk boundary so unrendered code does not read as adjacent", () => {
    const markup = renderToStaticMarkup(
      <AppPatchDiff
        changes={changes({
          files: [
            {
              path: "a.ts",
              status: "modified",
              added: 2,
              removed: 0,
              hunks: [
                {
                  old_start: 1,
                  new_start: 1,
                  lines: [{ kind: "add", text: "early", old: null, new: 1 }],
                },
                {
                  old_start: 40,
                  new_start: 41,
                  lines: [{ kind: "add", text: "late", old: null, new: 41 }],
                },
              ],
            },
          ],
        })}
      />,
    );

    expect(markup).toContain("@@ -40 +41 @@");
  });
});
