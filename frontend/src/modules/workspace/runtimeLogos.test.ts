import { describe, expect, it } from "vitest";

import {
  AppRuntimeLogo,
  ASSET_KIND_LOGOS,
  SqlLogo,
  VideoLogo,
  VideoWorkspaceLogo,
  WORKSPACE_KIND_LOGOS,
} from "./runtimeLogos";

describe("app runtime logo", () => {
  it("uses the dedicated runtime mark for app workspaces", () => {
    expect(WORKSPACE_KIND_LOGOS.app).toBe(AppRuntimeLogo);
    expect(ASSET_KIND_LOGOS.app_workspace).toBe(AppRuntimeLogo);
    expect(AppRuntimeLogo).not.toBe(SqlLogo);
  });
});

describe("video logos", () => {
  it("separates the Video asset mark from the Video Workspace mark", () => {
    expect(ASSET_KIND_LOGOS.video).toBe(VideoLogo);
    expect(ASSET_KIND_LOGOS.video_workspace).toBe(VideoWorkspaceLogo);
    expect(WORKSPACE_KIND_LOGOS.video).toBe(VideoWorkspaceLogo);
    expect(VideoWorkspaceLogo).not.toBe(VideoLogo);
  });
});
