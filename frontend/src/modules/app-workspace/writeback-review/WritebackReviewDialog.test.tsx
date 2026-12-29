// @vitest-environment jsdom
import { expect, it } from "vitest";

import { click, mount } from "@/components/ui/__tests__/mount";
import { Dialog } from "@/components/ui/dialog";

import { reviewField, reviewSource } from "./testReviews";
import type { WritebackReview } from "./types";
import { WritebackReviewButton } from "./WritebackReviewButton";
import { WritebackReviewDialog } from "./WritebackReviewDialog";

const COMPUTED =
  "Lodge computes this from other fields. Edit those fields instead.";

function sheet(index: number) {
  return reviewSource(
    [
      reviewField({
        key: `mapping-${index}:stage`,
        mapping_id: `mapping-${index}`,
      }),
    ],
    {
      key: `google_sheet:file-${index}`,
      name: `Roster ${index}`,
    },
  );
}

async function open(review: WritebackReview) {
  await mount(
    <Dialog open>
      <WritebackReviewDialog
        review={review}
        projectId="project-1"
        reload={async () => undefined}
      />
    </Dialog>,
  );
  return document.querySelector<HTMLElement>(
    '[data-testid="writeback-review"]',
  )!;
}

it("names the first two sheets a permission step unblocks and counts the rest", async () => {
  const dialog = await open({
    scope: "app",
    can_configure: true,
    sources: [1, 2, 3, 4].map(sheet),
  });

  expect(dialog.textContent).toContain(
    "1 step left: Allow Lodge to edit Google Sheets",
  );
  const steps = dialog.querySelector('[aria-label="Steps to fix"]')!;
  expect(steps.textContent).toContain("Roster 1, Roster 2 and 2 more");
  expect(steps.textContent).not.toContain("Roster 3");
});

it("counts a source's read-only fields beside the ones that write back", async () => {
  const dialog = await open({
    scope: "app",
    can_configure: true,
    sources: [
      reviewSource([
        reviewField({ status: "writes", problems: [] }),
        reviewField({
          key: "mapping-1:row_count",
          property: "row_count",
          label: "Row count",
          status: "read_only",
          problems: [],
          note: COMPUTED,
        }),
      ]),
    ],
  });

  expect(dialog.textContent).toContain("1 writes back, 1 read-only");
  expect(dialog.textContent).not.toContain("All write back");
});

it("says an edit goes to the cell it was read from when lineage names several", async () => {
  const targets = [1, 2, 3, 4, 5].map((index) => ({
    datatable_id: `table-${index}`,
    place: `Tab ${index}`,
    column: "stage",
    column_label: "Stage",
  }));
  const dialog = await open({
    scope: "app",
    can_configure: true,
    sources: [
      reviewSource([reviewField({ status: "writes", problems: [], targets })]),
    ],
  });

  await click(dialog.querySelector('[aria-label="Sources"] button')!);

  // Listed under each tab it writes to, naming the others.
  expect(dialog.textContent).toContain("Tab: Tab 1");
  expect(dialog.textContent).toContain("Tab: Tab 5");
  expect(dialog.textContent).toContain(
    "Writes to column StageAlso writes to: Tab 2 › Stage, Tab 3 › Stage, Tab 4 › Stage and 1 more",
  );
});

it("says edits made meanwhile are saved, never that Lodge refuses them", async () => {
  const dialog = await open({
    scope: "app",
    can_configure: true,
    sources: [1, 2].map(sheet),
  });

  expect(dialog.textContent).toContain(
    "Edits made meanwhile are saved in Lodge and sent once fixed.",
  );
  expect(dialog.textContent).not.toContain("refuses");
});

it("shows the same source count in the diagram as rows in the list", async () => {
  const dialog = await open({
    scope: "app",
    can_configure: true,
    sources: [
      sheet(1),
      sheet(2),
      reviewSource(
        [reviewField({ key: "m:ok", status: "writes", problems: [] })],
        {
          key: "google_sheet:file-9",
          name: "Writes fine",
        },
      ),
    ],
  });

  const rows = dialog.querySelectorAll('[aria-label="Sources"] > li');
  expect(rows).toHaveLength(3);
  expect(dialog.querySelector("figure")!.textContent).toContain("3 sources");
});

it("counts the edits waiting for each source", async () => {
  const dialog = await open({
    scope: "app",
    can_configure: true,
    sources: [reviewSource([reviewField()], { waiting_edits: 4 })],
  });

  expect(dialog.textContent).toContain("4 edits waiting");
  await click(dialog.querySelector('[aria-label="Sources"] button')!);
  expect(dialog.textContent).toContain(
    "4 edits are saved in Lodge and waiting. They reach this source once Lodge may edit it.",
  );
  expect(dialog.textContent).toContain(
    "Ready. Edits are saved in Lodge and reach this source once Lodge may edit it.",
  );
});

it("keeps a field whose column is not named editable and says edits wait for it", async () => {
  const dialog = await open({
    scope: "app",
    can_configure: true,
    sources: [
      reviewSource([
        reviewField({
          key: "m:contract_stage",
          label: "Contract stage",
          problems: [
            {
              fix: "pick_column",
              reason: "Lodge can't tell which source column this comes from.",
            },
          ],
          targets: [],
        }),
      ]),
    ],
  });

  await click(dialog.querySelector('[aria-label="Sources"] button')!);
  expect(dialog.textContent).toContain("Writes back once its column is picked");
  expect(dialog.textContent).toContain(
    "Edits are saved in Lodge and reach this source once its column is picked.",
  );
  expect(dialog.textContent).toContain("Pick column");
});

it("shows read-only sources honestly instead of claiming edits write back", async () => {
  const readOnlyReview: WritebackReview = {
    scope: "project",
    can_configure: true,
    sources: [
      reviewSource(
        [
          reviewField({
            key: "m:attack_direction",
            property: "attack_direction",
            label: "Attack direction",
            status: "read_only",
            queued: false,
            problems: [],
            note: "Lodge can read this source but never edits it.",
            targets: [],
          }),
        ],
        {
          key: "connection:espn-1",
          kind: "espn",
          name: "ESPN play-by-play",
        },
      ),
    ],
  };

  const dialog = await open(readOnlyReview);

  expect(dialog.textContent).toContain("1 source is read-only");
  expect(dialog.textContent).toContain(
    "1 field is read-only in Lodge because its source can’t take edits.",
  );
  expect(dialog.textContent).not.toContain("Every edit made in this app is written back");
  expect(dialog.textContent).not.toContain("Edits write back");
  expect(dialog.textContent).not.toContain("Pick column");
  expect(dialog.querySelector('[aria-label="Steps to fix"]')).toBeNull();
  expect(dialog.querySelector("figure")!.textContent).toContain("Read-only");

  // Publish-dialog inline button does not warn when every source is read-only.
  await mount(
    <WritebackReviewButton
      review={readOnlyReview}
      projectId="project-1"
      reload={async () => undefined}
    />,
  );
  expect(document.querySelector('[data-testid="writeback-review-open"]')).toBeNull();

  // Toolbar button stays available with a neutral lock label.
  await mount(
    <WritebackReviewButton
      review={readOnlyReview}
      projectId="project-1"
      reload={async () => undefined}
      toolbar
    />,
  );
  const trigger = document.querySelector<HTMLButtonElement>(
    '[data-testid="writeback-review-open"]',
  )!;
  expect(trigger.getAttribute("aria-label")).toContain("1 source is read-only");
  expect(trigger.className).toContain("text-muted-foreground");
});

it("lists what the app's actions send to other apps, and what stops one", async () => {
  const send = {
    operation: "comment_on_card",
    label: "Comment on card",
    kind: "asana",
    connection_name: "Asana",
    action: "asana.Story.create",
  };
  const dialog = await open({
    scope: "app",
    can_configure: true,
    sources: [],
    sends: [
      send,
      {
        ...send,
        operation: "tell",
        connection_name: "Team Slack",
        kind: "slack",
        action: "slack.Message.create",
        problem: "The connection needs reconnecting.",
      },
    ],
  });

  const rows = [
    ...dialog.querySelectorAll('ul[aria-label="Also sends to"] li'),
  ].map((row) => row.textContent);
  expect(rows).toEqual([
    "AsanaComment on an Asana taskSends",
    "Team SlackPost a message in a Slack channelThe connection needs reconnecting.Not sending",
  ]);
});
