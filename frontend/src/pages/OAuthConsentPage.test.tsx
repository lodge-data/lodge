import { renderToStaticMarkup } from "react-dom/server";
import type { ReactElement, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  state: [] as unknown[],
  index: 0,
  effects: [] as Array<() => unknown>,
  setters: [] as ReturnType<typeof vi.fn>[],
}));

vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: (initial: unknown) => {
    const setter = vi.fn();
    controls.setters.push(setter);
    return [controls.state[controls.index++] ?? initial, setter];
  },
  useEffect: (effect: () => unknown) => { controls.effects.push(effect); },
}));
vi.mock("react-router-dom", () => ({
  useLocation: () => ({ search: "?client_id=lmc_1" }),
}));
vi.mock("@/lib/i18n", () => ({
  defineSourceText: (text: string) => text,
  useI18n: () => ({
    t: (text: string, values?: Record<string, string>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => values?.[key] ?? ""),
  }),
}));
vi.mock("@/components/Brand", () => ({ Brand: () => null }));
vi.mock("@/api/client", () => ({
  apiFetch: controls.apiFetch,
  ApiRequestError: class ApiRequestError extends Error {},
}));

import { OAuthConsentPage, type ConsentContext } from "./OAuthConsentPage";
import { sameOriginReturnPath } from "@/components/layout/returnPath";

const context: ConsentContext = {
  client_name: "Claude",
  redirect_host: "claude.ai",
  account_email: "pat@example.com",
  tenant_name: "Acme Manufacturing",
  scopes: [
    { name: "read:projects", description: "List and read project metadata." },
    {
      name: "write:documents",
      description: "Upload, update, delete documents.",
    },
  ],
  projects: [
    { id: "p1", name: "Plant floor" },
    { id: "p2", name: "Warehouse" },
  ],
  consent_token: "signed.token",
  redirect_to: null,
};

function renderWith(state: unknown[]): ReactElement {
  controls.index = 0;
  controls.effects = [];
  controls.setters = [];
  controls.state = state;
  return OAuthConsentPage() as ReactElement;
}

function findForm(
  node: ReactNode,
): ReactElement<{ onSubmit: (e: unknown) => void }> {
  const element = node as ReactElement<{ children?: ReactNode }>;
  return element.props.children as ReactElement<{
    onSubmit: (e: unknown) => void;
  }>;
}

beforeEach(() => {
  controls.apiFetch.mockReset();
  vi.stubGlobal("window", { location: { assign: vi.fn() } });
});

describe("OAuthConsentPage", () => {
  it("requires a deliberate choice for external publishing and domain grants", async () => {
    controls.apiFetch.mockResolvedValue({ ...context, scopes: [
      ...context.scopes,
      { name: "manage:external-apps", description: "Manage external apps" },
      { name: "manage:app-domains", description: "Manage app domains" },
    ] });
    renderWith([null, false, "", new Set(), null, false]);
    controls.effects[0]();
    await vi.waitFor(() => expect(controls.setters[3]).toHaveBeenCalled());
    expect(controls.setters[3]).toHaveBeenCalledWith(new Set(["read:projects", "write:documents"]));
  });
  it("asks for one approval across the person's projects in their organization", () => {
    const markup = renderToStaticMarkup(
      renderWith([
        context,
        false,
        "p1",
        new Set(["read:projects", "write:documents"]),
        null,
        false,
      ]),
    );
    expect(markup).toContain("Allow Claude to use Lodge?");
    expect(markup).toContain(
      "Lodge will act as you, with your permissions, across your projects in Acme Manufacturing.",
    );
    expect(markup).toContain("Signed in as pat@example.com.");
    expect(markup).toContain("Upload, update, delete documents.");
    expect(markup).toContain("Approving sends a key to claude.ai.");
    expect(markup).toContain("Advanced");
    expect(markup).toContain("Limit this connection to one project");
    expect(markup).toContain(">Approve<");
    // No project picker unless the person limits the connection.
    expect(markup).not.toContain("<select");
    expect(markup).not.toContain("Plant floor");
  });

  it("shows the project picker under Advanced once the person limits the connection", () => {
    const markup = renderToStaticMarkup(
      renderWith([context, true, "p1", new Set(["read:projects"]), null, false]),
    );
    expect(markup).toContain("<select");
    expect(markup).toContain("Plant floor");
    expect(markup).toContain("Warehouse");
  });

  it("explains that domain routing requires an all-projects connection", () => {
    const markup = renderToStaticMarkup(renderWith([
      { ...context, scopes: [{ name: "manage:app-domains", description: "Manage app domains" }] },
      true, "p1", new Set(), null, false,
    ]));
    expect(markup).toContain("Requires access to all projects.");
    expect(markup).toMatch(/type="checkbox"[^>]*disabled/);
  });

  it("asks a person with no organization to choose a project", () => {
    const markup = renderToStaticMarkup(
      renderWith([
        { ...context, tenant_name: null },
        false,
        "p1",
        new Set(["read:projects"]),
        null,
        false,
      ]),
    );
    expect(markup).toContain(
      "Lodge will act as you, with your permissions, in the project you choose.",
    );
    expect(markup).toContain("<select");
    expect(markup).not.toContain("Advanced");
  });

  it("shows a loading skeleton before the request is read", () => {
    const markup = renderToStaticMarkup(
      renderWith([null, false, "", new Set(), null, false]),
    );
    expect(markup).toContain('data-testid="consent-loading"');
  });

  it("approves across the organization with no project by default", async () => {
    controls.apiFetch.mockResolvedValue({
      redirect_to: "https://claude.ai/cb?code=x",
    });
    const form = findForm(
      renderWith([
        context,
        false,
        "p1",
        new Set(["read:projects", "write:documents"]),
        null,
        false,
      ]),
    );
    form.props.onSubmit({ preventDefault: () => {} });
    await vi.waitFor(() => expect(window.location.assign).toHaveBeenCalled());
    const [url, options] = controls.apiFetch.mock.calls[0];
    expect(url).toBe("/oauth/authorize/decision");
    expect(JSON.parse(options.body)).toEqual({
      consent_token: "signed.token",
      approve: true,
      project_id: null,
      scopes: ["read:projects", "write:documents"],
    });
    expect(window.location.assign).toHaveBeenCalledWith(
      "https://claude.ai/cb?code=x",
    );
  });

  it("approves a limited connection with the chosen project and only the permissions left checked", async () => {
    controls.apiFetch.mockResolvedValue({
      redirect_to: "https://claude.ai/cb?code=x",
    });
    const form = findForm(
      renderWith([context, true, "p2", new Set(["read:projects"]), null, false]),
    );
    form.props.onSubmit({ preventDefault: () => {} });
    await vi.waitFor(() => expect(window.location.assign).toHaveBeenCalled());
    const [, options] = controls.apiFetch.mock.calls[0];
    expect(JSON.parse(options.body)).toEqual({
      consent_token: "signed.token",
      approve: true,
      project_id: "p2",
      scopes: ["read:projects"],
    });
  });
});

describe("sameOriginReturnPath", () => {
  it("keeps the query so an app authorization survives sign-in", () => {
    expect(sameOriginReturnPath("/oauth/authorize", "?client_id=lmc_1")).toBe(
      "/oauth/authorize?client_id=lmc_1",
    );
  });

  it("refuses paths that a browser would read as another host", () => {
    expect(sameOriginReturnPath("//evil.example", "?x=1")).toBe("/");
    expect(sameOriginReturnPath("https://evil.example", "")).toBe("/");
  });
});
