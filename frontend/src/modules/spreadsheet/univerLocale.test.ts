import { describe, expect, it } from "vitest";
import { loadUniverLocale, withCellAlertText } from "./univerLocale";

describe("loadUniverLocale", () => {
  it.each([
    ["en", "Error", "Number stored as text"],
    ["es", "Error", "Número almacenado como texto"],
    ["zh-TW", "錯誤", "以文字形式儲存的數字"],
  ])("gives the %s cell alert its words, not its keys", async (locale, title, text) => {
    const { messages } = await loadUniverLocale(locale);
    expect(messages["sheets-ui"]).toMatchObject({
      info: { error: title, forceStringInfo: text },
    });
  });
});

describe("withCellAlertText", () => {
  it("keeps every sheets-ui string, including one Univer already defines", () => {
    const merged = withCellAlertText({
      "sheets-numfmt-ui": { info: { error: "Error", forceStringInfo: "Stored as text" } },
      "sheets-ui": { info: { error: "Problem" }, title: "Sheets" },
    });
    expect(merged["sheets-ui"]).toEqual({
      title: "Sheets",
      info: { error: "Problem", forceStringInfo: "Stored as text" },
    });
  });
});
