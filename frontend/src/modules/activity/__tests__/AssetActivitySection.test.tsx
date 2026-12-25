// @vitest-environment jsdom
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import { mount } from "@/components/ui/__tests__/mount";
import type { ActivityPage } from "@/modules/activity/api";
import { AssetActivitySection } from "@/modules/activity/AssetActivitySection";

const listAssetActivity = vi.hoisted(() => vi.fn());
vi.mock("@/modules/activity/api", () => ({ listAssetActivity }));

const page: ActivityPage = {
  entries: [
    {
      id: "e1",
      verb: "entity.merged",
      actor_id: "u1",
      actor_display_name: "Dana Ruiz",
      project_id: "p1",
      asset_kind: "entity",
      asset_id: "a1",
      payload: {},
      emitted_at: new Date().toISOString(),
    },
  ],
  next_cursor: null,
};

describe("AssetActivitySection", () => {
  it("holds the rows' shape while the history loads", async () => {
    let resolve: (value: ActivityPage) => void = () => undefined;
    listAssetActivity.mockReturnValue(
      new Promise<ActivityPage>((done) => (resolve = done)),
    );
    const { host } = await mount(
      <AssetActivitySection assetKind="entity" assetId="a1" />,
    );

    const status = host.querySelector('[role="status"]');
    expect(status?.querySelectorAll("li")).toHaveLength(3);
    expect(host.querySelector('[data-testid="asset-activity-row"]')).toBeNull();

    await act(async () => resolve(page));
    expect(host.querySelector('[role="status"]')).toBeNull();
    expect(
      host.querySelector('[data-testid="asset-activity-row"]')?.textContent,
    ).toContain("Dana Ruiz");
  });
});
