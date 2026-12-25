import { describe, expect, it } from "vitest";
import { parseRebaseSelection, parseRevertSelection } from "./revertSelection";

const id = "00000000-0000-4000-8000-000000000001";
const other = "ABCDEF00-0000-4000-8000-000000000002";
describe("exact revert selection", () => {
  it("normalizes whitespace and case without dropping IDs", () => {
    expect(parseRevertSelection(` ${id},\n${other} `)).toEqual([
      id,
      other.toLowerCase(),
    ]);
  });
  it.each(["", "not-an-id", `${id},${id}`, `${other},${other.toLowerCase()}`])(
    "rejects empty, invalid or duplicate selections",
    (value) => {
      expect(parseRevertSelection(value)).toBeNull();
    },
  );
  it("refuses oversized input instead of truncating", () => {
    const ids = Array.from(
      { length: 20_001 },
      (_, i) => `00000000-0000-4000-8000-${i.toString(16).padStart(12, "0")}`,
    );
    expect(parseRevertSelection(ids.join("\n"))).toBeNull();
    expect(parseRevertSelection(ids.slice(0, 20_000).join("\n"))).toHaveLength(
      20_000,
    );
  });
});

describe("reviewed rebase selection", () => {
  const fingerprint = "a".repeat(64);
  it("preserves case-sensitive field paths and explicit side choices", () => {
    expect(
      parseRebaseSelection(
        `${id} branch ${fingerprint} field:/properties/Team%20Name=main`,
      )?.resolutions[id],
    ).toEqual({
      keep: "branch",
      main_fingerprint: fingerprint,
      "field:/properties/Team Name": "main",
    });
  });
  it.each([
    "field:/id=main",
    "field:/properties=main field:/properties/a=branch",
    "field:/properties/a=main field:/properties/a=main",
    "field:/properties/a~x=main",
    "field:/properties/a=newest",
    "field:/properties/%ZZ=main",
  ])("rejects invalid field choices: %s", (fields) => {
    expect(
      parseRebaseSelection(`${id} branch ${fingerprint} ${fields}`),
    ).toBeNull();
  });
  it("preserves automatic and explicitly reviewed choices", () => {
    expect(
      parseRebaseSelection(`${id}\n${other} branch ${fingerprint}`),
    ).toEqual({
      change_ids: [id, other.toLowerCase()],
      resolutions: {
        [other.toLowerCase()]: {
          keep: "branch",
          main_fingerprint: fingerprint,
        },
      },
    });
  });
  it.each([
    "",
    `${id}\n${id}`,
    `${id} branch`,
    `${id} branch bad`,
    `${id} newest ${fingerprint}`,
    `${id} main ${fingerprint} extra`,
  ])("rejects incomplete, duplicate or ambiguous instructions: %s", (value) => {
    expect(parseRebaseSelection(value)).toBeNull();
  });
});
