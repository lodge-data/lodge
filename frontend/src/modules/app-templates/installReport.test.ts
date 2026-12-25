import { describe, expect, it } from "vitest";

import { sourceText } from "@/lib/i18n";

import {
  createdLines,
  fitConversationPath,
  needsFitKindLabel,
  plainMissing,
} from "./installReport";

describe("install report", () => {
  it("encodes the whole fit prompt into the conversation route", () => {
    const prompt = `Fit Pipeline CRM & check: 100% of "deal" -> builder_candidate?\n${"x".repeat(20_000)}#end`;
    const path = fitConversationPath({ id: "c 1", project_id: "p1" }, prompt);
    expect(
      path.startsWith(
        "/projects/p1/research?conversation=c%201&agent=closed&q=",
      ),
    ).toBe(true);
    const url = new URL(path, "http://lodge.test");
    expect(url.searchParams.get("q")).toBe(prompt);
    expect(url.searchParams.get("agent")).toBe("closed");
    expect(url.hash).toBe("");
  });

  it("lists created kinds in plain words, singular and plural", () => {
    const lines = createdLines({
      rules: 1,
      operation_types: 3,
      apps: 1,
      pipelines: 0,
      widgets_new: 2,
    });
    expect(lines.map((line) => [line.count, sourceText(line.label)])).toEqual([
      [3, "actions"],
      [1, "rule"],
      [1, "app"],
      [2, "widgets new"],
    ]);
  });

  it("names needs-fit kinds and missing items in product words", () => {
    expect(sourceText(needsFitKindLabel("operation type"))).toBe("Action");
    expect(sourceText(needsFitKindLabel("agent task"))).toBe("Agent task");
    expect(plainMissing("entity type deal (skipped)")).toBe(
      "record type deal (skipped)",
    );
    expect(plainMissing("operation type set_follow_up (not installed)")).toBe(
      "action set_follow_up (not installed)",
    );
    expect(plainMissing("relationship type deal_touch")).toBe(
      "link type deal_touch",
    );
    expect(plainMissing("property next_action on builder_candidate")).toBe(
      "property next_action on builder_candidate",
    );
  });
});
