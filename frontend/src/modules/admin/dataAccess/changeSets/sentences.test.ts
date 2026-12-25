import { describe, expect, it } from "vitest";

import {
  applyingSentence,
  changeSentence,
  confirmationSentence,
  liveSentence,
  progressSentence,
  reasonSentence,
} from "./sentences";
import type { ApplyingJob, LiveSummary } from "./api";

const athletes = {
  key: "entity:athlete",
  singular: "athlete",
  plural: "athletes",
  total: 240,
};
const counts = (before: number, after: number, gained = 0, lost = 0) => ({
  total: 240,
  before,
  after,
  gained: Array.from({ length: gained }, (_, i) => `g${i}`),
  lost: Array.from({ length: lost }, (_, i) => `l${i}`),
});

describe("access change sentences", () => {
  it("says how many records a person will see, and from what", () => {
    expect(changeSentence("Theo Harlan", counts(3, 12, 9), athletes)).toBe(
      "Theo Harlan will see 12 of 240 athletes, up from 3.",
    );
    expect(changeSentence("Vic", counts(240, 0, 0, 240), athletes)).toBe(
      "Vic will see no athletes, down from 240.",
    );
    expect(changeSentence("Ann", counts(10, 240, 230), athletes)).toBe(
      "Ann will see all 240 athletes, up from 10.",
    );
    expect(changeSentence("Bo", counts(5, 5), athletes)).toBe(
      "Bo keeps seeing 5 of 240 athletes.",
    );
    expect(changeSentence("Cy", counts(5, 5, 1, 1), athletes)).toBe(
      "Cy will see 5 of 240 athletes, a different set than today.",
    );
  });

  it("reads live counts and reasons as sentences", () => {
    expect(liveSentence("Theo Harlan", 12, 240, athletes)).toBe(
      "Theo Harlan sees 12 of 240 athletes.",
    );
    expect(reasonSentence(true, "they manage this athlete")).toBe(
      "Can open it because they manage this athlete.",
    );
    expect(reasonSentence(false, "nothing they hold opens this athlete")).toBe(
      "Cannot open it because nothing they hold opens this athlete.",
    );
  });

  it("confirms live access against the approved preview", () => {
    const base: LiveSummary = {
      view: "summary",
      groups: [athletes],
      rules_applying: 0,
      records_on_hold: 0,
      people: [],
      warnings: [],
      preview_comparison: { change_set_id: "c", mismatches: 0 },
    };
    expect(confirmationSentence(base)).toBe(
      "Live access matches what was approved, for every person.",
    );
    expect(
      confirmationSentence({
        ...base,
        preview_comparison: { change_set_id: "c", mismatches: 2 },
      }),
    ).toBe("2 counts differ from what was approved.");
    expect(confirmationSentence({ ...base, rules_applying: 1 })).toBe(
      "Access is still being updated. Check again in a moment.",
    );
    expect(confirmationSentence({ ...base, records_on_hold: 3 }, true)).toBe(
      "Access is still being updated. Checking again shortly.",
    );
  });
});

describe("approval progress", () => {
  const started = Date.parse("2026-11-02T10:00:00Z");
  const job = (overrides: Partial<ApplyingJob> = {}): ApplyingJob => ({
    job_id: "j",
    kind: "input_approve",
    status: "running",
    processed: 1000,
    total: 4000,
    started_at: "2026-11-02T10:00:00Z",
    rule_name: "Managers see their athletes",
    source_kind: "existing",
    mapping_name: null,
    ...overrides,
  });

  it("names what each piece of approval work does", () => {
    expect(applyingSentence(job())).toBe(
      "Reviewing the records “Managers see their athletes” reads",
    );
    expect(
      applyingSentence(job({ source_kind: "mapping", mapping_name: "Roster" })),
    ).toBe(
      "Reviewing rows from the mapping “Roster” for “Managers see their athletes”",
    );
    expect(applyingSentence(job({ kind: "rule_apply" }))).toBe(
      "Applying “Managers see their athletes” to every record and person",
    );
  });

  it("estimates the time left from the pace so far", () => {
    // 1,000 of 4,000 in two minutes leaves about six minutes.
    expect(progressSentence(job(), started + 120_000)).toBe(
      "1,000 of about 4,000 checked. About 6 minutes left.",
    );
    expect(progressSentence(job({ processed: 3990 }), started + 120_000)).toBe(
      "3,990 of about 4,000 checked. Less than a minute left.",
    );
    expect(progressSentence(job({ processed: 4100 }), started + 1000)).toBe(
      "4,100 records checked, finishing up.",
    );
    expect(progressSentence(job({ status: "succeeded" }), started)).toBe(
      "Done.",
    );
    expect(progressSentence(job({ status: "queued" }), started)).toBe(
      "Waiting to start.",
    );
  });
});
