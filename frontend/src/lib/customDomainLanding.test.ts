import { describe, expect, it } from "vitest";
import { isLandingCandidate, landingFor } from "./customDomainLanding";

const branding = {
  landings: [
    { path: "/", link: "exapp_root" },
    { path: "/scouting", link: "exapp_scout" },
  ],
};

describe("custom domain landings", () => {
  it("opens the app mapped to the path", () => {
    expect(landingFor("/", branding)).toBe("/a/exapp_root");
    expect(landingFor("/scouting", branding)).toBe("/a/exapp_scout");
    expect(landingFor("/Scouting/", branding)).toBe("/a/exapp_scout");
  });

  it("opens the Apps page where the domain maps it", () => {
    const appsPage = { landings: [{ path: "/", opens: "apps_page" as const, link: null }] };
    expect(landingFor("/", appsPage)).toBe("/apps");
    expect(landingFor("/scouting", appsPage)).toBeNull();
    // An app landing whose app stopped resolving opens nothing.
    expect(landingFor("/", { landings: [{ path: "/", opens: "app" as const, link: null }] })).toBeNull();
  });

  it("leaves every other path and host alone", () => {
    expect(landingFor("/login", branding)).toBeNull();
    expect(landingFor("/", { landings: [] })).toBeNull();
    expect(landingFor("/", null)).toBeNull();
    expect(landingFor("/", undefined)).toBeNull();
  });

  it("only considers the root and single segments", () => {
    expect(isLandingCandidate("/")).toBe(true);
    expect(isLandingCandidate("/scouting")).toBe(true);
    expect(isLandingCandidate("/projects/p/research")).toBe(false);
  });
});
