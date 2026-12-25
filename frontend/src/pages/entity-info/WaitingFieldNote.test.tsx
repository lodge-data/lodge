// @vitest-environment jsdom
import { expect, it, vi } from "vitest";

import { mount } from "@/components/ui/__tests__/mount";

const toasts = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
}));
vi.mock("@/lib/toastBus", () => ({
  showSuccessToast: toasts.success,
  showWarningToast: toasts.warning,
  showErrorToast: vi.fn(),
}));

import { announceSavedEdit } from "./sourceWritebackFeedback";
import { WaitingFieldNote } from "./WaitingFieldNote";

it("names where a saved edit goes once Lodge may edit the source", async () => {
  const { host } = await mount(
    <WaitingFieldNote places={["SITE WORK LOG / East Wing, F12"]} />,
  );
  const note = host.querySelector('[data-testid="writeback-waiting"]')!;
  expect(note.getAttribute("aria-label")).toBe(
    "Saved. Will reach SITE WORK LOG / East Wing, F12 once Lodge may edit it.",
  );
});

it("says the edit waits for its column when no cell is known yet", async () => {
  const { host } = await mount(<WaitingFieldNote places={[null]} />);
  expect(
    host
      .querySelector('[data-testid="writeback-waiting"]')!
      .getAttribute("aria-label"),
  ).toBe(
    "Saved. Will reach its source once someone picks the column it comes from.",
  );
});

it("shows nothing for a field with no waiting edit", async () => {
  const { host } = await mount(<WaitingFieldNote places={undefined} />);
  expect(host.querySelector('[data-testid="writeback-waiting"]')).toBeNull();
});

it("confirms a queued edit as saved, not as a warning", () => {
  announceSavedEdit("Saved.", [
    {
      property: "stage",
      mapping_id: "mapping-1",
      mapping_name: "Roster",
      status: "queued",
      message: "Lodge can read this sheet but not edit it.",
      locations: ["Roster / Athletes, C4"],
      lodge_value: "Closed",
      source_value: "Closed",
      read_value: "Lead",
      source_current_values: [],
      writeback_id: "w-1",
    },
  ]);
  expect(toasts.success).toHaveBeenCalledWith(
    "Saved. Will reach Roster / Athletes, C4 once Lodge may edit it.",
  );
  expect(toasts.warning).not.toHaveBeenCalled();
});
