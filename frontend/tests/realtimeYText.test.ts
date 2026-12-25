import { describe, expect, it } from "vitest";
import * as Y from "yjs";
import { replaceYText } from "../src/modules/realtime/yText";

describe("replaceYText", () => {
  it("keeps an observed remote edit when applying a stale-client follow-up edit", () => {
    const doc = new Y.Doc();
    const text = doc.getText("source_code");
    text.insert(0, "return input");

    text.insert(6, " cleaned");
    replaceYText(text, text.toString(), "return cleaned input + 1");

    expect(text.toString()).toBe("return cleaned input + 1");
  });

  it("does not replace the entire document for a suffix edit", () => {
    const doc = new Y.Doc();
    const text = doc.getText("source_code");
    text.insert(0, "alpha beta gamma");

    let deleted = 0;
    text.observe((event) => {
      for (const delta of event.delta) {
        if (delta.delete) deleted += delta.delete;
      }
    });

    replaceYText(text, text.toString(), "alpha beta gamma delta");

    expect(text.toString()).toBe("alpha beta gamma delta");
    expect(deleted).toBe(0);
  });
});
