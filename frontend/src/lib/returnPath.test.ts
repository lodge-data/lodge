import { describe, expect, it } from "vitest";
import { needsFullPageLoad, safeReturnPath } from "./returnPath";

describe("safeReturnPath", () => {
  it.each(["/", "/projects/p/research", "/a/exapp_abc", "/search?q=x#top"])(
    "keeps the same-origin path %s",
    (path) => expect(safeReturnPath(path)).toBe(path),
  );

  it.each([
    null,
    "",
    "https://evil.example",
    "//evil.example",
    "/\\evil.example",
    "/\t/evil.example",
    "/\n/evil.example",
    "/path\\with\\backslashes",
    "relative",
    "/" + "a".repeat(2048),
  ])("refuses %j", (path) => expect(safeReturnPath(path)).toBeNull());
});

describe("needsFullPageLoad", () => {
  it("loads hosted apps, embeds and shares afresh", () => {
    expect(needsFullPageLoad("/a/exapp_abc")).toBe(true);
    expect(needsFullPageLoad("/a/exapp_abc?x=1")).toBe(true);
    expect(needsFullPageLoad("/share/tok")).toBe(true);
    expect(needsFullPageLoad("/projects/p")).toBe(false);
    expect(needsFullPageLoad("/a/x/y")).toBe(false);
  });

  it("loads the Apps page afresh, outside the platform's routes", () => {
    expect(needsFullPageLoad("/apps")).toBe(true);
    expect(needsFullPageLoad("/apps?org=acme")).toBe(true);
    expect(needsFullPageLoad("/apps/x")).toBe(false);
  });
});

describe("needsFullPageLoad for a connector sign-in", () => {
  it("leaves the app so the server can send the browser to the provider", () => {
    expect(
      needsFullPageLoad(
        "/api/connectors/oauth/google_drive/authorize?project_id=p&account_id=a",
      ),
    ).toBe(true);
    expect(needsFullPageLoad("/api/connectors/oauth/google_drive/callback")).toBe(false);
    expect(needsFullPageLoad("/api/connectors/accounts")).toBe(false);
  });
});
