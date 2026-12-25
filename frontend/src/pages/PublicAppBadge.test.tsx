// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  badgeHref,
  parsePublicAppBadge,
  reportBadgeViewOnce,
  type PublicAppBadge,
} from "@/modules/app-workspace/publicAppBadge";
import { BuildYourOwnLine, PublicAppBadgeProvider } from "./PublicAppBadge";
import { PublicAppCorner } from "./PublicAppChrome";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LINK = `pub_${"c".repeat(40)}`;
const APP_ID = "a0000104-0000-4000-9000-000000000104";
const BADGE: PublicAppBadge = {
  referral_code: "lr_0123456789abcdef",
  app_id: APP_ID,
  utm_source: null,
  utm_campaign: null,
};

let root: Root | null = null;
let container: HTMLDivElement | null = null;
let fetchImpl: ReturnType<typeof vi.fn<typeof fetch>>;

beforeEach(() => {
  fetchImpl = vi.fn<typeof fetch>(async () => new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetchImpl);
  window.sessionStorage.clear();
});

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
  root = null;
  container = null;
  vi.unstubAllGlobals();
});

function render(badge: PublicAppBadge | null, link: string | null = LINK) {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  act(() =>
    root!.render(
      <PublicAppBadgeProvider link={link} badge={badge}>
        <PublicAppCorner appearance="light" onToggleAppearance={null} />
        <BuildYourOwnLine />
      </PublicAppBadgeProvider>,
    ),
  );
  return container;
}

function events() {
  return fetchImpl.mock.calls.map(([url, init]) => ({
    url: String(url),
    body: JSON.parse(String(init?.body)) as { action: string; surface: string },
  }));
}

describe("badgeHref", () => {
  it("carries the source, medium, the app id as campaign and the referral code", () => {
    const url = new URL(badgeHref(BADGE));
    expect(`${url.origin}${url.pathname}`).toBe("https://lodgelabs.ai/signup.html");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      utm_source: "built_with_lodge",
      utm_medium: "app_badge",
      utm_campaign: APP_ID,
      ref: "lr_0123456789abcdef",
    });
  });

  it("leaves ref off when the app has no code", () => {
    const url = new URL(badgeHref({ ...BADGE, referral_code: null }));
    expect(url.searchParams.has("ref")).toBe(false);
    expect(url.searchParams.get("utm_campaign")).toBe(APP_ID);
  });

  it("carries the campaign tags the app's managers set in place of the defaults", () => {
    const url = new URL(
      badgeHref({ ...BADGE, utm_source: "free-tool", utm_campaign: "match-two-lists" }),
    );
    expect(Object.fromEntries(url.searchParams)).toEqual({
      utm_source: "free-tool",
      utm_medium: "app_badge",
      utm_campaign: "match-two-lists",
      ref: "lr_0123456789abcdef",
    });
  });
});

describe("parsePublicAppBadge", () => {
  it("reads a served badge and refuses anything without an app id", () => {
    expect(parsePublicAppBadge({ referral_code: "lr_0123456789abcdef", app_id: APP_ID })).toEqual(BADGE);
    expect(parsePublicAppBadge({ referral_code: 7, app_id: APP_ID })).toEqual({
      ...BADGE,
      referral_code: null,
    });
    expect(
      parsePublicAppBadge({ app_id: APP_ID, utm_source: "free-tool", utm_campaign: 3 }),
    ).toEqual({ ...BADGE, referral_code: null, utm_source: "free-tool" });
    expect(parsePublicAppBadge({ referral_code: "lr_0123456789abcdef" })).toBeNull();
    expect(parsePublicAppBadge(null)).toBeNull();
    expect(parsePublicAppBadge("badge")).toBeNull();
  });
});

describe("reportBadgeViewOnce", () => {
  it("reports one view per app and surface in a session", () => {
    const storage = window.sessionStorage;
    reportBadgeViewOnce(LINK, BADGE, "chrome", storage);
    reportBadgeViewOnce(LINK, BADGE, "chrome", storage);
    reportBadgeViewOnce(LINK, BADGE, "sign_in", storage);
    expect(events().map((event) => event.body)).toEqual([
      { action: "viewed", surface: "chrome" },
      { action: "viewed", surface: "sign_in" },
    ]);
    expect(events()[0]!.url).toContain(`/public-apps/${LINK}/badge-events`);
  });

  it("still reports when storage throws", () => {
    const broken = {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
      removeItem: () => {
        throw new Error("blocked");
      },
    };
    reportBadgeViewOnce(LINK, BADGE, "chrome", broken);
    reportBadgeViewOnce(LINK, BADGE, "chrome", null);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });
});

describe("the badge and the build-your-own line", () => {
  it("link to signup with the referral code, privately, and report the view and the click", () => {
    const view = render(BADGE);
    const links = [...view.querySelectorAll<HTMLAnchorElement>("a")];
    expect(links.map((link) => link.textContent)).toEqual([
      "Built with Lodge",
      "Build your own app like this with Lodge",
    ]);
    for (const link of links) {
      expect(link.href).toBe(badgeHref(BADGE));
      expect(link.rel).toBe("noopener noreferrer");
      expect(link.target).toBe("_blank");
    }

    act(() => links[1]!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true })));
    expect(events().map((event) => event.body)).toEqual([
      { action: "viewed", surface: "chrome" },
      { action: "viewed", surface: "sign_in" },
      { action: "clicked", surface: "sign_in" },
    ]);
  });

  it("render nothing and report nothing when the app hides its badge", () => {
    const view = render(null);
    expect(view.querySelectorAll("a")).toHaveLength(0);
    expect(view.textContent).not.toContain("Lodge");
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("render nothing without a public link token", () => {
    const view = render(BADGE, null);
    expect(view.querySelectorAll("a")).toHaveLength(0);
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});
