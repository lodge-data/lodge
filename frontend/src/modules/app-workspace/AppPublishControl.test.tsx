// @vitest-environment jsdom
import { act, type ComponentProps } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const publication = vi.hoisted(() => ({
  fetchPublicAppPublication: vi.fn(),
  buildAndPublishPublicApp: vi.fn(),
  revokePublicApp: vi.fn(),
  updatePublicAppSources: vi.fn(),
  publicAppLink: vi.fn(),
  updatePublicAppBadge: vi.fn(),
}));
const access = vi.hoisted(() => ({
  fetchAccess: vi.fn(),
  saveAccess: vi.fn(),
}));
let walkthrough: ComponentProps<
  typeof import("./PublicAppAccessWalkthrough").PublicAppAccessWalkthrough
>;

vi.mock("./appPublication", () => publication);
vi.mock("./publicAppAccess", async (original) => ({
  ...(await original<typeof import("./publicAppAccess")>()),
  ...access,
}));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
const sourcesMount = vi.hoisted(() => vi.fn());
const evidenceMount = vi.hoisted(() => vi.fn());

vi.mock("./PublicAppSources", () => ({
  PublishedAppSources: () => {
    sourcesMount();
    return <div data-testid="sources-panel">Sources panel</div>;
  },
  SourceProjectChoices: () => null,
  SourceProjectsReview: () => null,
}));
vi.mock("./PublicAppEvidenceDocuments", () => ({
  PublishedAppEvidenceDocuments: () => {
    evidenceMount();
    return <div data-testid="evidence-panel">Evidence panel</div>;
  },
}));
vi.mock("./PublicAppAccessWalkthrough", () => ({
  PublicAppAccessWalkthrough: (props: typeof walkthrough) => {
    walkthrough = props;
    return props.trailingSteps?.[0]?.render("link");
  },
}));

import { AppPublishControl } from "./AppPublishControl";
import { BLOCKED_REVIEW } from "./writeback-review/testReviews";

beforeEach(() => {
  vi.clearAllMocks();
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: null,
  });
  access.fetchAccess.mockResolvedValue({ mode: "organization", sign_in: null });
});

let root: Root;
let node: HTMLDivElement;
async function mount() {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () =>
    root.render(
      <MemoryRouter>
        <AppPublishControl
          workspaceId="app"
          projectId="project"
          appName="App"
          currentRevision={1}
          colorScheme="light"
        />
      </MemoryRouter>,
    ),
  );
}
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove();
  vi.unstubAllGlobals();
});

async function clickTab(name: string) {
  const tab = [
    ...document.querySelectorAll<HTMLButtonElement>('[role="tab"]'),
  ].find((button) => button.textContent?.includes(name));
  expect(tab).toBeDefined();
  await act(async () => tab!.click());
}

it("shows source problems during first publication review", async () => {
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: null,
    writeback_review: BLOCKED_REVIEW,
  });
  await mount();
  const review = renderToStaticMarkup(<>{walkthrough.review}</>);
  expect(review).toContain("Edits to 1 field don’t reach its spreadsheet yet.");
});

it("links to the normal Library flow and accurately describes permitted actions", async () => {
  await mount();
  const link = node.querySelector('a[href="/projects/project/workspace"]');
  expect(link?.textContent).toBe("Open Library");
  expect(link?.getAttribute("rel")).toBe("noopener noreferrer");
  expect(node.textContent).toContain("Signed-in Lodge users can run actions");
  expect(node.textContent).not.toContain("Visitors cannot change data");
});

it("does not publish or change local policy state after eligibility refusal", async () => {
  access.saveAccess.mockRejectedValue(
    new Error("This app is private or restricted."),
  );
  await mount();
  expect(access.fetchAccess).toHaveBeenCalled();
  await act(async () => {
    await expect(walkthrough.onSubmit({ mode: "link" })).rejects.toThrow(
      "private",
    );
  });
  expect(publication.buildAndPublishPublicApp).not.toHaveBeenCalled();
  expect(walkthrough.initial?.mode).toBe("organization");
});

it("publishes a new app for each viewer to choose light or dark, in Lodge's colors", async () => {
  access.saveAccess.mockResolvedValue({ mode: "link", sign_in: null });
  publication.buildAndPublishPublicApp.mockResolvedValue({
    can_manage: true,
    publication: null,
  });
  await mount();
  await act(async () => {
    await walkthrough.onSubmit({ mode: "link" });
  });
  expect(publication.buildAndPublishPublicApp).toHaveBeenCalledWith(
    "app",
    {
      mode: "system",
      tone: "neutral",
      tokens: {},
      default_appearance: "system",
    },
    [],
  );
});

it("keeps a pinned app's colors on republish until the publisher lets viewers choose", async () => {
  const published = {
    id: "p1",
    revision: 1,
    published_at: "2026-11-12T00:00:00Z",
    published_by: null,
    token: "exapp_token",
    sources: [],
    viewer_source_project_ids: [],
    evidence_documents: [],
    theme_mode: "dark",
    default_appearance: "system",
    logo: null,
  };
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: published,
  });
  publication.buildAndPublishPublicApp.mockResolvedValue({
    can_manage: true,
    publication: published,
  });
  publication.publicAppLink.mockReturnValue("https://lodge.test/a/exapp_token");
  await mount();
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: published,
    writeback_review: BLOCKED_REVIEW,
  });
  await act(async () => {
    node
      .querySelector<HTMLButtonElement>('button[aria-label="Public link"]')
      ?.click();
  });
  expect(document.body.textContent).toContain(
    "Edits to 1 field don’t reach its spreadsheet yet.",
  );
  await clickTab("Appearance");
  const colors = () =>
    [...document.querySelectorAll<HTMLLabelElement>("label")]
      .find((label) => label.textContent?.includes("Keep your current colors"))
      ?.querySelector<HTMLInputElement>("input");
  const republish = () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")].find((button) =>
      button.textContent?.includes("Republish revision"),
    );
  expect(colors()?.checked).toBe(true);
  await act(async () => republish()?.click());
  expect(publication.buildAndPublishPublicApp).toHaveBeenLastCalledWith(
    "app",
    { mode: "light", tone: "neutral", tokens: {} },
    undefined,
  );
  // A pinned app decides light or dark itself: no default to choose.
  expect(document.querySelector("select")).toBeNull();

  await act(async () => colors()?.click());
  expect(colors()?.checked).toBe(false);
  expect(document.body.textContent).toContain(
    "Republish to apply the new look.",
  );
  await act(async () => republish()?.click());
  expect(publication.buildAndPublishPublicApp).toHaveBeenLastCalledWith(
    "app",
    {
      mode: "system",
      tone: "neutral",
      tokens: {},
      default_appearance: "system",
    },
    undefined,
  );
});

it("republishes with the default appearance the publisher picks, keeping the viewer's switch", async () => {
  const published = {
    id: "p1",
    revision: 1,
    published_at: "2026-11-12T00:00:00Z",
    published_by: null,
    token: "exapp_token",
    sources: [],
    viewer_source_project_ids: [],
    evidence_documents: [],
    theme_mode: "system",
    default_appearance: "light",
    logo: null,
  };
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: published,
  });
  publication.buildAndPublishPublicApp.mockResolvedValue({
    can_manage: true,
    publication: { ...published, default_appearance: "dark" },
  });
  publication.publicAppLink.mockReturnValue("https://lodge.test/a/exapp_token");
  await mount();
  await act(async () => {
    node
      .querySelector<HTMLButtonElement>('button[aria-label="Public link"]')
      ?.click();
  });
  await clickTab("Appearance");
  const opensIn = () => document.querySelector<HTMLSelectElement>("select");
  const republish = () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")].find((button) =>
      button.textContent?.includes("Republish revision"),
    );

  // The live publication's default is shown in plain words.
  expect(opensIn()?.value).toBe("light");
  expect(opensIn()?.selectedOptions[0]?.textContent).toBe("Light mode");
  expect(
    [...(opensIn()?.options ?? [])].map((option) => option.textContent),
  ).toEqual(["Each viewer's device setting", "Light mode", "Dark mode"]);
  expect(document.body.textContent).not.toContain(
    "Republish to apply the new look.",
  );

  await act(async () => {
    const select = opensIn()!;
    select.value = "dark";
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(document.body.textContent).toContain(
    "Republish to apply the new look.",
  );
  await act(async () => republish()?.click());

  expect(publication.buildAndPublishPublicApp).toHaveBeenLastCalledWith(
    "app",
    { mode: "system", tone: "neutral", tokens: {}, default_appearance: "dark" },
    undefined,
  );
  expect(opensIn()?.value).toBe("dark");
  expect(document.body.textContent).not.toContain(
    "Republish to apply the new look.",
  );
});

it("republishes with a chosen sign-in logo, keeps it on later republishes, and removes it", async () => {
  const logo = `data:image/png;base64,${btoa("\x89PNG\r\n\x1a\n")}`;
  const published = {
    id: "p1",
    revision: 1,
    published_at: "2026-11-12T00:00:00Z",
    published_by: null,
    token: "exapp_token",
    sources: [],
    viewer_source_project_ids: [],
    evidence_documents: [],
    theme_mode: "system",
    default_appearance: "system",
    logo: null as string | null,
  };
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: published,
  });
  publication.buildAndPublishPublicApp.mockImplementation(
    async (_id: string, theme: { logo?: string }) => ({
      can_manage: true,
      publication: { ...published, logo: theme.logo ?? null },
    }),
  );
  publication.publicAppLink.mockReturnValue("https://lodge.test/a/exapp_token");
  await mount();
  await act(async () => {
    node
      .querySelector<HTMLButtonElement>('button[aria-label="Public link"]')
      ?.click();
  });
  await clickTab("Appearance");
  const republish = () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")].find((button) =>
      button.textContent?.includes("Republish revision"),
    );
  const file = document.querySelector<HTMLInputElement>(
    '[data-testid="app-logo-file"]',
  )!;
  expect(file.accept).toBe("image/svg+xml,image/png,image/jpeg,image/webp");

  // An outside or oversized file is refused before anything is sent.
  const choose = async (chosen: File) => {
    Object.defineProperty(file, "files", {
      value: [chosen],
      configurable: true,
    });
    await act(async () => {
      file.dispatchEvent(new Event("change", { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
  };
  await choose(new File(["GIF89a"], "logo.gif", { type: "image/gif" }));
  expect(document.body.textContent).toContain(
    "Choose an SVG, PNG, JPEG or WebP image.",
  );
  await choose(
    new File([new Uint8Array(64 * 1024 + 1)], "big.png", { type: "image/png" }),
  );
  expect(document.body.textContent).toContain(
    "The logo must be at most 64 KB.",
  );

  await choose(
    new File(
      [new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])],
      "logo.png",
      { type: "image/png" },
    ),
  );
  expect(
    document.querySelector<HTMLImageElement>('img[alt="Sign-in logo"]')?.src,
  ).toBe(logo);
  expect(document.body.textContent).toContain(
    "Republish to apply the new look.",
  );
  await act(async () => republish()?.click());
  expect(publication.buildAndPublishPublicApp).toHaveBeenLastCalledWith(
    "app",
    {
      mode: "system",
      tone: "neutral",
      tokens: {},
      default_appearance: "system",
      logo,
    },
    undefined,
  );
  expect(document.body.textContent).not.toContain(
    "Republish to apply the new look.",
  );

  // A later republish keeps the live logo without choosing it again.
  await act(async () => republish()?.click());
  expect(publication.buildAndPublishPublicApp).toHaveBeenLastCalledWith(
    "app",
    expect.objectContaining({ logo }),
    undefined,
  );

  await act(async () =>
    document
      .querySelector<HTMLButtonElement>('button[aria-label="Remove logo"]')
      ?.click(),
  );
  await act(async () => republish()?.click());
  expect(publication.buildAndPublishPublicApp).toHaveBeenLastCalledWith(
    "app",
    {
      mode: "system",
      tone: "neutral",
      tokens: {},
      default_appearance: "system",
    },
    undefined,
  );
});

it("shows the new link after an organization app is opened to anyone with the link", async () => {
  const published = (token: string) => ({
    id: "p1",
    revision: 1,
    published_at: "2026-11-12T00:00:00Z",
    published_by: null,
    token,
    sources: [],
    viewer_source_project_ids: [],
    evidence_documents: [],
    theme_mode: "system",
    default_appearance: "system",
    logo: null,
  });
  publication.fetchPublicAppPublication
    .mockResolvedValueOnce({
      can_manage: true,
      publication: published("exapp_old"),
    })
    .mockResolvedValueOnce({
      can_manage: true,
      publication: published("exapp_new"),
    });
  publication.publicAppLink.mockImplementation(
    (token: string) => `https://lodge.test/a/${token}`,
  );
  access.saveAccess.mockResolvedValue({ mode: "link", sign_in: null });
  await mount();
  // The publisher is told before saving that the current link will stop working.
  const review = walkthrough.review as { props: { children: string } };
  expect(review.props.children).toContain("the current link stops working");

  await act(async () => {
    await walkthrough.onSubmit({ mode: "link" });
  });

  // The server retired the old link; the dialog reads the publication again.
  expect(publication.fetchPublicAppPublication).toHaveBeenCalledTimes(2);
  expect(publication.buildAndPublishPublicApp).not.toHaveBeenCalled();
  expect(publication.publicAppLink).toHaveBeenLastCalledWith("exapp_new");
  expect(walkthrough.review).toBeNull();
});

const livePublication = {
  id: "p1",
  revision: 1,
  published_at: "2026-11-12T00:00:00Z",
  published_by: null,
  token: "exapp_token",
  sources: [],
  viewer_source_project_ids: [],
  evidence_documents: [],
  theme_mode: "system",
  default_appearance: "system",
  logo: null,
  badge_shown: true,
};

async function openBadgeSetting() {
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: livePublication,
  });
  publication.publicAppLink.mockReturnValue("https://lodge.test/a/exapp_token");
  await mount();
  await act(async () => {
    node
      .querySelector<HTMLButtonElement>('button[aria-label="Public link"]')
      ?.click();
  });
  await clickTab("Appearance");
  return () =>
    [...document.querySelectorAll<HTMLLabelElement>("label")]
      .find((label) => label.textContent?.includes("Show Built with Lodge"))
      ?.querySelector<HTMLInputElement>("input");
}

it("shows Built with Lodge by default and saves hiding it without republishing", async () => {
  publication.updatePublicAppBadge.mockResolvedValue({
    can_manage: true,
    publication: { ...livePublication, badge_shown: false },
  });
  const badge = await openBadgeSetting();
  expect(badge()?.checked).toBe(true);

  await act(async () => badge()?.click());

  expect(publication.updatePublicAppBadge).toHaveBeenCalledWith("app", false);
  expect(publication.buildAndPublishPublicApp).not.toHaveBeenCalled();
  expect(badge()?.checked).toBe(false);
  expect(document.body.textContent).toContain(
    "Viewers see no Lodge badge or link.",
  );
});

it("keeps the badge setting and says so when saving it fails", async () => {
  publication.updatePublicAppBadge.mockRejectedValue(new Error("offline"));
  const badge = await openBadgeSetting();

  await act(async () => badge()?.click());

  expect(badge()?.checked).toBe(true);
  expect(document.querySelector('[role="alert"]')?.textContent).toContain(
    "offline",
  );
});

it("flags unpublished changes right on the toolbar when saved revision is ahead of live", async () => {
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: { ...livePublication, revision: 2 },
  });
  publication.publicAppLink.mockReturnValue("https://lodge.test/a/exapp_token");
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () =>
    root.render(
      <MemoryRouter>
        <AppPublishControl
          workspaceId="app"
          projectId="project"
          appName="App"
          currentRevision={5}
          colorScheme="light"
        />
      </MemoryRouter>,
    ),
  );
  const button = node.querySelector<HTMLButtonElement>(
    'button[aria-label="Unpublished changes — republish"]',
  );
  expect(button).not.toBeNull();
  expect(button?.textContent).toContain("Unpublished");
});

it("organizes the public link dialog into tabs and defers loading Sources and Evidence until opened", async () => {
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: {
      ...livePublication,
      sources: [
        {
          project_id: "src-1",
          project_name: "Alpha",
          status: "pending",
          approved_at: null,
          revoked_at: null,
          reading: false,
        },
      ],
      evidence_documents: [
        { document_id: "doc-1", title: "Spec", released: true },
        { document_id: "doc-2", title: "Notes", released: true },
      ],
    },
  });
  publication.publicAppLink.mockReturnValue("https://lodge.test/a/exapp_token");
  await mount();
  await act(async () => {
    node
      .querySelector<HTMLButtonElement>('button[aria-label="Public link"]')
      ?.click();
  });

  // Overview shows the link, open-in-new-tab anchor, and access action without mounting secondary tabs.
  const openLink = document.querySelector<HTMLAnchorElement>(
    'a[href="https://lodge.test/a/exapp_token"]',
  );
  expect(openLink?.getAttribute("rel")).toBe("noopener noreferrer");
  expect(sourcesMount).not.toHaveBeenCalled();
  expect(evidenceMount).not.toHaveBeenCalled();

  const tabTexts = [...document.querySelectorAll('[role="tab"]')].map(
    (t) => t.textContent,
  );
  expect(tabTexts).toEqual(["Overview", "Appearance", "Sources1", "Evidence2"]);

  await clickTab("Sources");
  expect(sourcesMount).toHaveBeenCalledTimes(1);
  expect(
    document.querySelector('[data-testid="sources-panel"]'),
  ).not.toBeNull();

  await clickTab("Evidence");
  expect(evidenceMount).toHaveBeenCalledTimes(1);
  expect(
    document.querySelector('[data-testid="evidence-panel"]'),
  ).not.toBeNull();
});

it("offers an auto-suggested subdomain step during first publish and submits it atomically", async () => {
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: null,
    subdomain_base: "lodge.ac",
    can_manage_custom_domains: true,
  });
  access.saveAccess.mockResolvedValue({ mode: "organization", sign_in: null });
  publication.buildAndPublishPublicApp.mockResolvedValue({
    can_manage: true,
    publication: {
      ...livePublication,
      subdomain_slug: "basketball-tempo-study",
      subdomain_url: "https://basketball-tempo-study.lodge.ac",
      subdomain_base: "lodge.ac",
    },
    subdomain_base: "lodge.ac",
    can_manage_custom_domains: true,
  });

  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () =>
    root.render(
      <MemoryRouter>
        <AppPublishControl
          workspaceId="app"
          projectId="project"
          appName="Basketball Tempo Study"
          currentRevision={1}
          colorScheme="light"
        />
      </MemoryRouter>,
    ),
  );
  // Open the publish walkthrough to seed the suggested slug.
  await act(async () => {
    node.querySelector<HTMLButtonElement>('button[aria-label="Publish"]')?.click();
  });

  const webStep = walkthrough.trailingSteps?.find(
    (s) => s.label === "Web address",
  );
  expect(webStep).toBeDefined();
  const markup = renderToStaticMarkup(<>{webStep!.render("organization")}</>);
  expect(markup).toContain("basketball-tempo-study");
  expect(markup).toContain(".lodge.ac");
  expect(markup).toContain("/admin/custom-domains");
  expect(webStep!.problem?.()).toBeNull();

  await act(async () => {
    await walkthrough.onSubmit({ mode: "organization" });
  });
  expect(publication.buildAndPublishPublicApp).toHaveBeenCalledWith(
    "app",
    {
      mode: "system",
      tone: "neutral",
      tokens: {},
      default_appearance: "system",
    },
    [],
    "basketball-tempo-study",
  );
});

it("republishes with a chosen browser favicon, keeps it on later republishes, and removes it", async () => {
  const favicon = `data:image/png;base64,${btoa("\x89PNG\r\n\x1a\n")}`;
  const published = {
    ...livePublication,
    favicon: null as string | null,
  };
  publication.fetchPublicAppPublication.mockResolvedValue({
    can_manage: true,
    publication: published,
  });
  publication.buildAndPublishPublicApp.mockImplementation(
    async (_id: string, theme: { favicon?: string }) => ({
      can_manage: true,
      publication: { ...published, favicon: theme.favicon ?? null },
    }),
  );
  publication.publicAppLink.mockReturnValue("https://lodge.test/a/exapp_token");
  await mount();
  await act(async () => {
    node
      .querySelector<HTMLButtonElement>('button[aria-label="Public link"]')
      ?.click();
  });
  await clickTab("Appearance");

  const file = document.querySelector<HTMLInputElement>(
    '[data-testid="app-favicon-file"]',
  )!;
  const republish = () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")].find((button) =>
      button.textContent?.includes("Republish revision"),
    );

  Object.defineProperty(file, "files", {
    value: [
      new File(
        [new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])],
        "favicon.png",
        { type: "image/png" },
      ),
    ],
    configurable: true,
  });
  await act(async () => {
    file.dispatchEvent(new Event("change", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 20));
  });

  expect(
    document.querySelector<HTMLImageElement>('img[alt="Browser favicon"]')?.src,
  ).toBe(favicon);
  await act(async () => republish()?.click());
  expect(publication.buildAndPublishPublicApp).toHaveBeenLastCalledWith(
    "app",
    {
      mode: "system",
      tone: "neutral",
      tokens: {},
      default_appearance: "system",
      favicon,
    },
    undefined,
  );

  await act(async () =>
    document
      .querySelector<HTMLButtonElement>('button[aria-label="Remove favicon"]')
      ?.click(),
  );
  await act(async () => republish()?.click());
  expect(publication.buildAndPublishPublicApp).toHaveBeenLastCalledWith(
    "app",
    {
      mode: "system",
      tone: "neutral",
      tokens: {},
      default_appearance: "system",
    },
    undefined,
  );
});
