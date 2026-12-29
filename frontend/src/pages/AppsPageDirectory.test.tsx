// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AppsPageApp } from "@/modules/apps-page/appsPageData";
import { AppsPageDirectory } from "./AppsPageDirectory";

const { starApp } = vi.hoisted(() => ({ starApp: vi.fn() }));
vi.mock("@/modules/apps-page/appsPageData", async (original) => ({
  ...(await original<typeof import("@/modules/apps-page/appsPageData")>()),
  starApp,
}));

function app(name: string, organization: string): AppsPageApp {
  return {
    key: name,
    id: `id-${name}`,
    name,
    description: null,
    logo: null,
    place: "Operations",
    projectId: `project-${organization}`,
    organization,
    updatedAt: null,
    published: null,
    starred: false,
    href: "/a/x",
    thumbnail: null,
    guest: null,
  };
}

let root: Root;
let container: HTMLDivElement;

function render(apps: AppsPageApp[]) {
  act(() =>
    root.render(
      <AppsPageDirectory
        sections={[
          {
            key: "member",
            kind: "member",
            organization: null,
            person: { name: "Ada", email: null },
            apps,
          },
        ]}
        platform={false}
        brandLogo={null}
        env={{ keep: window.localStorage, now: () => 0 }}
        onSignOut={() => undefined}
      />,
    ),
  );
}

const sections = () =>
  [...container.querySelectorAll("section")].map((section) => [
    section.getAttribute("aria-label"),
    ...[...section.querySelectorAll("li a")].map((link) => link.textContent),
  ]);
const star = (name: string) =>
  container.querySelector<HTMLButtonElement>(`button[aria-label="Star ${name}"]`);

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  window.localStorage.clear();
  window.history.replaceState(null, "", "/apps");
  starApp.mockReset();
  container = document.body.appendChild(document.createElement("div"));
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

describe("AppsPageDirectory", () => {
  it("groups apps of several organizations and reopens on the address's search", () => {
    render([app("Crew", "Alder"), app("Orders", "Bistro")]);
    expect(sections()).toEqual([
      ["Alder", "Crew"],
      ["Bistro", "Orders"],
    ]);
    act(() => root.unmount());
    window.history.replaceState(null, "", "/apps?q=ord");
    root = createRoot(container);
    render([app("Crew", "Alder"), app("Orders", "Bistro")]);
    expect(sections()).toEqual([["Bistro", "Orders"]]);
  });

  it("moves a starred app to the top, and back when the star is refused", async () => {
    let refuse: (reason: Error) => void = () => undefined;
    starApp.mockReturnValue(new Promise((_, reject) => (refuse = reject)));
    render([app("Crew", "Alder"), app("Orders", "Alder")]);
    act(() => star("Orders")?.click());
    expect(sections()).toEqual([
      ["Starred", "Orders"],
      ["Other apps", "Crew"],
    ]);
    expect(starApp).toHaveBeenCalledWith("project-Alder", "id-Orders", true);
    await act(async () => refuse(new Error("refused")));
    expect(sections()).toEqual([["Your apps", "Crew", "Orders"]]);
    expect(container.querySelector('[role="alert"]')?.textContent).toContain("could not be saved");
  });

  it("shows no search or controls for a single app", () => {
    render([app("Crew", "Alder")]);
    expect(container.querySelector("input")).toBeNull();
    expect(container.querySelector('[role="toolbar"]')).toBeNull();
  });
});
