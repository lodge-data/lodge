import { describe, expect, it } from "vitest";
import {
  confirmEffect,
  confirmOutcome,
  hasWaitingSheets,
  heldRecordLinks,
  heldRecordName,
  heldRecordWhen,
  recordTypes,
  sheetTitle,
  type HeldRecord,
  type WaitingSheet,
} from "./hiddenRecords";

const sheet = (overrides: Partial<WaitingSheet> = {}): WaitingSheet => ({
  key: "k",
  mapping_id: "m",
  name: "Acme athletes master",
  makes: "athlete_record",
  edited_in_lodge: false,
  updates_paused: false,
  records: 4,
  state: "needs_confirmation",
  can_confirm: true,
  rules: [],
  types: [],
  held: null,
  ...overrides,
});

const record = (overrides: Partial<HeldRecord> = {}): HeldRecord => ({
  id: "r",
  kind: "entity",
  type: "social_account",
  name: "instagram · @melracroft",
  added_at: "2026-12-12T15:00:00Z",
  changed_at: "2026-12-12T15:00:02Z",
  linked: [],
  linked_total: 0,
  ...overrides,
});

describe("sheetTitle", () => {
  it("names the sheet and the records it makes without repeating 'record'", () => {
    expect(sheetTitle(sheet())).toBe("Acme athletes master (athlete records)");
    expect(sheetTitle(sheet({ makes: "person" }))).toBe(
      "Acme athletes master (person records)",
    );
  });

  it("names the sheet alone when it makes no single kind of record", () => {
    expect(sheetTitle(sheet({ makes: null }))).toBe("Acme athletes master");
  });

  it("calls in-app edits what they are", () => {
    expect(sheetTitle(sheet({ edited_in_lodge: true, makes: null }))).toBe(
      "Added or changed in Lodge",
    );
  });
});

describe("hasWaitingSheets", () => {
  it("shows a sheet whose updates are paused while no record is hidden", () => {
    expect(
      hasWaitingSheets({
        hidden: 0,
        checking: 0,
        sheets: [sheet({ updates_paused: true, records: 0 })],
      }),
    ).toBe(true);
  });

  it("shows hidden records", () => {
    expect(hasWaitingSheets({ hidden: 2, checking: 0, sheets: [] })).toBe(true);
  });

  it("hides the card when nothing waits", () => {
    expect(hasWaitingSheets({ hidden: 0, checking: 3, sheets: [] })).toBe(
      false,
    );
  });
});

describe("recordTypes", () => {
  it("lists each type with its count, in the order given", () => {
    expect(
      recordTypes(
        sheet({
          types: [
            { type: "person", records: 15 },
            { type: "intake_submission", records: 4 },
          ],
        }),
      ),
    ).toBe("15 person, 4 intake submission");
  });

  it("says nothing when the types are unknown", () => {
    expect(recordTypes(sheet())).toBe("");
  });
});

describe("confirmOutcome", () => {
  it("adds nothing when every rule was confirmed", () => {
    expect(confirmOutcome({ confirmed: 2, not_allowed: [], failed: [] })).toBe(
      "",
    );
  });

  it("names what the person could not confirm and who can", () => {
    expect(
      confirmOutcome({
        confirmed: 1,
        not_allowed: ["Contracts"],
        failed: [{ rule: "Staff", reason: "The sheet has not synced yet." }],
      }),
    ).toBe(
      "You cannot confirm it for Contracts. Ask a project admin who manages that access. " +
        "Staff could not be confirmed: The sheet has not synced yet.",
    );
  });
});

describe("held records", () => {
  it("names a record, or its type when it has no name", () => {
    expect(heldRecordName(record())).toBe("instagram · @melracroft");
    expect(heldRecordName(record({ name: " " }))).toBe(
      "Unnamed social account",
    );
  });

  it("says added for a record written once and changed for one edited since", () => {
    expect(heldRecordWhen(record(), "en-US")).toBe("Added Dec 12");
    expect(
      heldRecordWhen(
        record({
          added_at: "2026-10-01T15:00:00Z",
          changed_at: "2026-12-12T15:00:00Z",
        }),
        "en-US",
      ),
    ).toBe("Changed Dec 12");
    expect(
      heldRecordWhen(record({ added_at: null, changed_at: null }), "en-US"),
    ).toBeNull();
  });

  it("names linked records and counts the rest", () => {
    expect(heldRecordLinks(record())).toBeNull();
    expect(
      heldRecordLinks(record({ linked: ["Melra Croft"], linked_total: 1 })),
    ).toBe("Linked to Melra Croft");
    expect(
      heldRecordLinks(record({ linked: ["A", "B", "C"], linked_total: 5 })),
    ).toBe("Linked to A, B, C and 2 more");
  });

  it("says who confirming shows the records to, in the rules' words", () => {
    const rule = {
      id: "1",
      name: "People and their accounts follow their athletes",
      records: 22,
      state: "needs_confirmation" as const,
      can_confirm: true,
    };
    expect(confirmEffect(sheet({ rules: [rule] }))).toBe(
      'Confirming shows these records to the people "People and their accounts follow their athletes" gives access to.',
    );
    expect(
      confirmEffect(
        sheet({ rules: [rule, { ...rule, id: "2", name: "Staff" }] }),
      ),
    ).toBe(
      'Confirming shows these records to the people "People and their accounts follow their athletes", "Staff" give access to.',
    );
  });
});
