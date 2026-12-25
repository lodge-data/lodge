// @vitest-environment jsdom
import { expect, it, vi } from "vitest";

import { click, mount } from "@/components/ui/__tests__/mount";
import { EntityProfileFieldEditor } from "./EntityProfileFieldEditor";

const REASON =
  "Lodge computes this from other fields. Edit those fields instead.";

it("shows a locked field read-only with the reason instead of opening the editor", async () => {
  const { host } = await mount(
    <EntityProfileFieldEditor
      entityId="entity-1"
      field={{ kind: "property", name: "row_count", value: 3 }}
      onSaved={vi.fn()}
      lockedReason={REASON}
    />,
  );
  const button = host.querySelector<HTMLButtonElement>("button")!;
  expect(button.getAttribute("aria-disabled")).toBe("true");
  expect(button.getAttribute("aria-label")).toContain(REASON);
  await click(button);
  expect(document.querySelector('[role="dialog"]')).toBeNull();
});
