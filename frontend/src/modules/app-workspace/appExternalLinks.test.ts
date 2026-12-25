import { runInNewContext } from "node:vm";
import { afterEach, expect, it, vi } from "vitest";
import {
  APP_EXTERNAL_LINK,
  externalLinksBootstrap,
  openAppExternalLink,
} from "./appExternalLinks";

afterEach(() => vi.unstubAllGlobals());
it("opens web links only during a real user activation, without an opener or referrer", () => {
  const open = vi.fn();
  const activation = { isActive: false };
  vi.stubGlobal("window", {
    open,
    location: { origin: "https://lodge.test" },
  });
  vi.stubGlobal("navigator", { userActivation: activation });
  openAppExternalLink("https://example.com/report");
  expect(open).not.toHaveBeenCalled();
  activation.isActive = true;
  for (const href of [
    null,
    "javascript:alert(1)",
    "data:text/html,test",
    "blob:https://example.com/x",
    "/relative",
    "http://[",
    "https://user:password@example.com",
    "https://lodge.test/api",
    "https://lodge.test/api/connectors/oauth/google/authorize",
  ])
    openAppExternalLink(href);
  expect(open).not.toHaveBeenCalled();
  openAppExternalLink("https://example.com/report");
  expect(open).toHaveBeenCalledExactlyOnceWith(
    "https://example.com/report",
    "_blank",
    "noopener,noreferrer",
  );
});

function bootstrap() {
  let click!: (event: Record<string, unknown>) => void;
  const postMessage = vi.fn();
  class Anchor {
    href: string;
    target: string;
    download: boolean;
    constructor(href: string, target = "", download = false) {
      this.href = href;
      this.target = target;
      this.download = download;
    }
    hasAttribute(name: string) {
      return name === "href" || (name === "download" && this.download);
    }
  }
  const context = {
    URL,
    HTMLAnchorElement: Anchor,
    document: {
      addEventListener: (_: string, handler: typeof click) => {
        click = handler;
      },
    },
    window: {
      location: {
        href: "https://lodge.test/app-preview-host.html",
        origin: "https://lodge.test",
      },
      parent: { postMessage },
    } as Record<string, unknown>,
  };
  runInNewContext(externalLinksBootstrap("nonce"), context);
  return { postMessage, click, Anchor, window: context.window };
}
it("routes trusted external anchors through the current app session", () => {
  const { postMessage, click, Anchor } = bootstrap();
  const preventDefault = vi.fn();
  const event = {
    isTrusted: true,
    defaultPrevented: false,
    button: 0,
    preventDefault,
    composedPath: () => [new Anchor("https://example.com/report")],
  };
  click({ ...event, isTrusted: false });
  click({ ...event, defaultPrevented: true });
  click({ ...event, button: 2 });
  expect(postMessage).not.toHaveBeenCalled();
  click(event);
  expect(preventDefault).toHaveBeenCalledOnce();
  expect(postMessage).toHaveBeenCalledExactlyOnceWith(
    {
      type: APP_EXTERNAL_LINK,
      nonce: "nonce",
      href: "https://example.com/report",
    },
    "*",
  );
});
it("preserves app navigation, hash links, and download handling", () => {
  const { postMessage, click, Anchor } = bootstrap();
  const preventDefault = vi.fn();
  for (const anchor of [
    new Anchor("#details"),
    new Anchor("/accounts"),
    new Anchor("mailto:hello@example.com"),
    new Anchor("https://example.com/report", "", true),
  ]) {
    click({
      isTrusted: true,
      defaultPrevented: false,
      button: 0,
      preventDefault,
      composedPath: () => [anchor],
    });
  }
  expect(postMessage).not.toHaveBeenCalled();
  expect(preventDefault).not.toHaveBeenCalled();
});
it("routes window.open web URLs through the host and returns null", () => {
  const { postMessage, window } = bootstrap();
  const open = window.open as (target?: string) => unknown;
  for (const target of [
    undefined,
    "",
    "  ",
    "javascript:alert(1)",
    "mailto:a@b.c",
    "http://[",
  ])
    expect(open(target)).toBeNull();
  expect(postMessage).not.toHaveBeenCalled();
  expect(open("https://example.com/report")).toBeNull();
  expect(open("/projects/p/entities/e")).toBeNull();
  expect(postMessage.mock.calls).toEqual([
    [
      {
        type: APP_EXTERNAL_LINK,
        nonce: "nonce",
        href: "https://example.com/report",
      },
      "*",
    ],
    [
      {
        type: APP_EXTERNAL_LINK,
        nonce: "nonce",
        href: "https://lodge.test/projects/p/entities/e",
      },
      "*",
    ],
  ]);
});
it("opens Lodge pages but not Lodge's API", () => {
  const open = vi.fn();
  vi.stubGlobal("window", { open, location: { origin: "https://lodge.test" } });
  vi.stubGlobal("navigator", { userActivation: { isActive: true } });
  openAppExternalLink("https://lodge.test/api/files/f/download");
  openAppExternalLink("https://lodge.test/projects/p/entities/e");
  openAppExternalLink("https://example.com/api/report");
  expect(open.mock.calls.map(([href]) => href)).toEqual([
    "https://lodge.test/projects/p/entities/e",
    "https://example.com/api/report",
  ]);
});
