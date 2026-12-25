import { describe, expect, it } from "vitest";
import {
  boundNetworkWorkspaceViewers,
  networkWorkspacePresencePath,
  type NetworkWorkspaceViewer,
} from "./useNetworkWorkspacePresence";

describe("network workspace presence", () => {
  it("uses the shared asset-presence boundary", () => {
    expect(networkWorkspacePresencePath("workspace-1")).toBe(
      "/assets/network_workspace/workspace-1/presence",
    );
  });

  it("bounds collaborator state rendered in the workspace", () => {
    const viewers: NetworkWorkspaceViewer[] = Array.from(
      { length: 60 },
      (_, index) => ({
        user_id: `user-${index}`,
        display_name: `Viewer ${index}`,
        avatar_url: null,
        last_seen_at: "2026-08-12T12:00:00Z",
      }),
    );

    expect(boundNetworkWorkspaceViewers(viewers)).toHaveLength(50);
    expect(viewers).toHaveLength(60);
  });
});
