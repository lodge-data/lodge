import { describe, expect, it } from "vitest";

import {
  fieldsByPlace,
  fieldState,
  reviewSteps,
  searchFields,
  sortedSources,
  summarize,
} from "./model";
import { BLOCKED_REVIEW, reviewField, reviewSource } from "./testReviews";
import type { WritebackReview } from "./types";

const COMPUTED =
  "Lodge computes this from other fields. Edit those fields instead.";

describe("write-back review model", () => {
  it("reads a field waiting only on permission as queued, any other block as a fix", () => {
    expect(fieldState(reviewField())).toBe("queued");
    expect(
      fieldState(
        reviewField({
          queued: false,
          problems: [{ fix: "pick_column", reason: "Lodge can't tell." }],
        }),
      ),
    ).toBe("fix");
    expect(
      fieldState(
        reviewField({ status: "read_only", problems: [], note: COMPUTED }),
      ),
    ).toBe("read_only");
    expect(fieldState(reviewField({ status: "writes", problems: [] }))).toBe(
      "writes",
    );
  });

  it("makes one step per login and permission, however many fields wait on it", () => {
    const directory = reviewSource(
      [
        reviewField({
          key: "mapping-2:org_unit",
          mapping_id: "mapping-2",
          property: "org_unit",
          problems: [
            {
              fix: "allow_edits",
              reason: "Lodge can read this source but not edit it.",
              action: "google_directory.User.update",
              account_id: "account-2",
            },
          ],
        }),
      ],
      {
        key: "connection:dir",
        kind: "google_directory",
        name: "Google Workspace directory",
      },
    );
    const review: WritebackReview = {
      ...BLOCKED_REVIEW,
      sources: [
        reviewSource([
          reviewField(),
          reviewField({ key: "mapping-1:school", property: "school" }),
        ]),
        reviewSource(
          [reviewField({ key: "mapping-3:name", mapping_id: "mapping-3" })],
          {
            key: "google_sheet:file-2",
            name: "Pipeline",
          },
        ),
        directory,
      ],
    };
    const steps = reviewSteps(review);
    expect(steps.count).toBe(2);
    expect(
      steps.allow.map((step) => [
        step.action,
        step.fieldKeys.size,
        step.sources.length,
      ]),
    ).toEqual([
      ["google_drive.Row.update", 3, 2],
      ["google_directory.User.update", 1, 1],
    ]);
  });

  it("counts a field read-only anywhere as read-only, not blocked", () => {
    const review: WritebackReview = {
      ...BLOCKED_REVIEW,
      sources: [
        reviewSource([reviewField()]),
        reviewSource(
          [reviewField({ status: "read_only", problems: [], note: COMPUTED })],
          { key: "google_sheet:file-2", name: "Dashboard" },
        ),
        reviewSource(
          [reviewField({ key: "m:email", status: "writes", problems: [] })],
          {
            key: "google_sheet:file-3",
            name: "Intake",
          },
        ),
      ],
    };
    expect(summarize(review)).toEqual({
      fields: 1,
      blockedFields: 0,
      refusedFields: 0,
      readOnlyFields: 1,
      sources: 3,
      blockedSources: 1,
      spreadsheets: true,
    });
  });

  it("lists sources to fix first and an unavailable source last", () => {
    const review: WritebackReview = {
      ...BLOCKED_REVIEW,
      sources: [
        reviewSource([reviewField({ status: "read_only", problems: [] })], {
          key: "unavailable",
          kind: "",
          name: "Unavailable source",
        }),
        reviewSource([reviewField({ status: "writes", problems: [] })], {
          key: "google_sheet:a",
          name: "A sheet",
        }),
        reviewSource([reviewField()], {
          key: "google_sheet:z",
          name: "Z sheet",
        }),
      ],
    };
    expect(sortedSources(review).map((source) => source.name)).toEqual([
      "Z sheet",
      "A sheet",
      "Unavailable source",
    ]);
  });

  it("finds fields by label, source, tab and column", () => {
    expect(
      searchFields(BLOCKED_REVIEW, "roster").map(({ field }) => field.key),
    ).toEqual(["mapping-1:stage"]);
    expect(searchFields(BLOCKED_REVIEW, "nothing here")).toEqual([]);
  });

  it("lists each field under every tab it writes to, untargeted fields last", () => {
    const tab = (place: string, column: string) => ({
      datatable_id: `table-${place}`,
      place,
      column,
      column_label: column,
    });
    const source = reviewSource([
      reviewField({
        key: "m:age",
        label: "Age",
        targets: [tab("Club Grounds", "Age")],
      }),
      reviewField({
        key: "m:manager",
        label: "Site manager",
        targets: [
          tab("Annex Sites", "Site manager"),
          tab("V2 Site Work Intake", "Site manager indoor"),
          tab("V2 Site Work Intake", "Site manager outdoor"),
        ],
      }),
      reviewField({
        key: "m:total",
        label: "Total",
        status: "read_only",
        queued: false,
        problems: [],
        targets: [],
      }),
    ]);
    const groups = fieldsByPlace(source);
    expect(groups.map((group) => group.place)).toEqual([
      "Annex Sites",
      "Club Grounds",
      "V2 Site Work Intake",
      null,
    ]);
    expect(groups[0]!.fields.map((f) => f.label)).toEqual(["Site manager"]);
    expect(groups[1]!.fields.map((f) => f.label)).toEqual(["Age"]);
    expect(groups[2]!.fields.map((f) => f.label)).toEqual(["Site manager"]);
    expect(groups[3]!.fields.map((f) => f.label)).toEqual(["Total"]);
  });

  it("counts sources and refused fields in one place", () => {
    const review: WritebackReview = {
      ...BLOCKED_REVIEW,
      sources: [
        reviewSource([reviewField()], { waiting_edits: 3 }),
        reviewSource(
          [
            reviewField({
              key: "m2:stage",
              queued: false,
              problems: [{ fix: "pick_column", reason: "Pick one." }],
            }),
          ],
          { key: "google_sheet:file-2", name: "Pipeline", waiting_edits: 1 },
        ),
        reviewSource(
          [reviewField({ key: "m3:x", status: "writes", problems: [] })],
          { key: "google_sheet:file-3", name: "Writes fine" },
        ),
      ],
    };
    const summary = summarize(review);
    expect(summary.sources).toBe(3);
    expect(summary.blockedSources).toBe(2);
    expect(summary.blockedFields).toBe(2);
    expect(summary.refusedFields).toBe(1);
  });
});
