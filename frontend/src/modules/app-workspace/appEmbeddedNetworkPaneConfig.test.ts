import { describe, expect, it } from "vitest";

import {
  embeddedNetworkTheme,
  embeddedNetworkThemeOverride,
  parseEmbeddedNetwork,
  readFrameTheme,
} from "./appEmbeddedNetworkPaneConfig";

describe("embeddedNetworkThemeOverride", () => {
  it("accepts only light or dark from embed options", () => {
    expect(
      embeddedNetworkThemeOverride({ embed_options: { theme: "light" } }),
    ).toBe("light");
    expect(
      embeddedNetworkThemeOverride({ embed_options: { theme: "dark" } }),
    ).toBe("dark");
    expect(
      embeddedNetworkThemeOverride({ embed_options: { theme: "sepia" } }),
    ).toBeNull();
    expect(embeddedNetworkThemeOverride({})).toBeNull();
  });
});

describe("embeddedNetworkTheme", () => {
  const host = {
    mode: "dark" as const,
    tone: "warm" as const,
    tokens: { "--background": "black" },
  };

  it("follows the host, or drops the host's tokens for a pinned other mode", () => {
    expect(embeddedNetworkTheme(host, {})).toBe(host);
    expect(
      embeddedNetworkTheme(host, { embed_options: { theme: "dark" } }),
    ).toBe(host);
    expect(
      embeddedNetworkTheme(host, { embed_options: { theme: "light" } }),
    ).toEqual({ mode: "light", tone: "warm", tokens: {} });
  });
});

describe("parseEmbeddedNetwork", () => {
  const visibility = (controls?: unknown) =>
    parseEmbeddedNetwork({
      graphs: [{ kind: "ontology", view: "geographic" }],
      embed_options: { controls },
    }).visibility;

  it("keeps the footer and replay clock for when they have something to say", () => {
    expect(visibility()).toMatchObject({ status: "problems", timeline: "recorded" });
    expect(visibility({ filters: false })).toMatchObject({
      status: "problems",
      timeline: "recorded",
      filters: false,
    });
  });

  it("does what the app asks for by name", () => {
    expect(visibility({ status: true, timeline: false })).toMatchObject({
      status: true,
      timeline: false,
    });
    expect(visibility(false)).toMatchObject({ status: false, timeline: false });
    expect(visibility({ all: false, timeline: true })).toMatchObject({
      status: false,
      timeline: true,
    });
  });
});

describe("readFrameTheme", () => {
  it("keeps only a light or dark theme and known, bounded tokens", () => {
    expect(
      readFrameTheme({
        mode: "light",
        tone: "loud",
        tokens: {
          "--background": "white",
          "--not-a-token": "x",
          "--foreground": "y".repeat(513),
          "--border": 4,
        },
      }),
    ).toEqual({ mode: "light", tone: "neutral", tokens: { "--background": "white" } });
    expect(readFrameTheme({ mode: "system", tone: "neutral", tokens: {} })).toBeNull();
    expect(readFrameTheme({ mode: "dark", tone: "warm" })).toBeNull();
    expect(readFrameTheme(null)).toBeNull();
  });
});
