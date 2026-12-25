import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

const temporaryDirectories: string[] = [];

afterEach(() => {
  for (const directory of temporaryDirectories.splice(0)) {
    rmSync(directory, { recursive: true });
  }
});

function scan(source: string) {
  const directory = mkdtempSync(join(tmpdir(), "lodge-i18n-coverage-"));
  temporaryDirectories.push(directory);
  writeFileSync(join(directory, "fixture.tsx"), source);
  return JSON.parse(
    execFileSync(
      process.execPath,
      ["scripts/check-i18n-coverage.mjs", "--src", directory],
      { cwd: process.cwd(), encoding: "utf8" },
    ),
  ) as {
    findingCount: number;
    findings: Array<{ kind: string; text: string }>;
  };
}

describe("i18n coverage scanner", () => {
  it("detects copy across JSX, registries, helpers, assignments, and embedded values", () => {
    const result = scan(`
      const MENU_LABELS = { open: "Open menu" };
      function Search({ placeholder = "Search by name" }) { return placeholder; }
      function statusLabel() { return "Ready now"; }
      function Example() {
        let summary = "Initial summary";
        summary = "Updated summary";
        if (failed) throw new Error("Operation failed");
        return <Widget emptyMessage="Nothing here">Visible copy</Widget>;
      }
      i18nT("Status: {detail}", { detail: enabled ? "enabled" : "disabled" });
    `);

    expect(result.findings.map((finding) => finding.kind)).toEqual(
      expect.arrayContaining([
        "variable-copy:MENU_LABELS",
        "variable-copy:placeholder",
        "function-output",
        "variable-copy:summary",
        "assignment-copy:summary",
        "error-message",
        "attribute:emptyMessage",
        "jsx-text",
        "embedded-message-value",
      ]),
    );
  });

  it("permits localized copy and machine-authored values", () => {
    const result = scan(`
      const MENU_LABELS = { open: defineText("Open menu") };
      const geometry = { shapeLabel: "Polygon" };
      const largestLabel = "d";
      const saveStatus = "saved";
      const fieldPlaceholder = "field_name";
      const coordinates = i18nT("Coordinates: {axis}", { axis: "X" });
      function statusLabel() { return i18nT("Ready now"); }
      function fail() { throw new Error(defineSourceText("Operation failed")); }
      function Example() {
        return <Widget emptyMessage={i18nT("Nothing here")}>{i18nT("Visible copy")}</Widget>;
      }
    `);

    expect(result.findings).toEqual([]);
  });

  it("rejects module-scope source translation that freezes the startup locale", () => {
    const result = scan(`
      const frozen = defineSourceText("Frozen label");
      function dynamicLabel() { return defineSourceText("Dynamic label"); }
    `);

    expect(result.findings).toEqual([
      expect.objectContaining({ kind: "module-source-translation" }),
    ]);
  });

  it("rejects translating code, commands, URLs, paths, and style classes", () => {
    const result = scan(`
      const path = i18nT("scripts/dr/restore.sh");
      const command = i18nT("python -m backend.scripts.restore run");
      const endpoint = i18nT("POST /api/admin/jobs");
      const url = i18nT("https://example.test/callback");
      const width = i18nT("w-2/3");
    `);

    expect(result.findings).toHaveLength(5);
    expect(result.findings.every((finding) => finding.kind === "translated-machine-content")).toBe(true);
  });
});
