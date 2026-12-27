import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

// No jsdom in this repo: presentational states render as static markup, and
// the network helpers are checked with apiFetch mocked.
vi.mock("@/components/workbench/ConfigurationWalkthrough", () => ({
  ConfigurationWalkthrough: ({
    children,
    canContinue,
    onSubmit,
  }: {
    children: ReactNode;
    canContinue: boolean;
    onSubmit: () => void;
  }) => (
    <section>
      {children}
      <button
        disabled={!canContinue}
        onClick={onSubmit}
        data-testid="oauth-app-save"
      >
        Save
      </button>
    </section>
  ),
  ConfigurationFieldLabel: ({ label }: { label: string }) => (
    <span>{label}</span>
  ),
}));
const { apiFetchMock } = vi.hoisted(() => ({ apiFetchMock: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch: apiFetchMock }));

import {
  OAuthAppInstructions,
  OAuthAppWalkthrough,
} from "./OAuthAppWalkthrough";
import {
  fetchOAuthApps,
  findOAuthApp,
  isOAuthAppReady,
  oauthAppInstructionsText,
  saveOAuthClient,
  type OAuthAppSetup,
} from "./oauthAppsApi";

const GOOGLE: OAuthAppSetup = {
  secret_namespace: "oauth.google",
  app_name: "Google",
  console_url: "https://console.cloud.google.com/apis/credentials",
  steps: ["Create an OAuth client ID of type Web application."],
  status: "needs_client",
  connectors: [
    {
      connector_type: "gmail",
      display_name: "Gmail",
      redirect_uri:
        "https://lodge.example.org/api/connectors/oauth/gmail/callback",
      scopes: ["https://www.googleapis.com/auth/gmail.readonly"],
      required_apis: ["Gmail API"],
    },
    {
      connector_type: "google_drive",
      display_name: "Google Drive",
      redirect_uri:
        "https://lodge.example.org/api/connectors/oauth/google_drive/callback",
      scopes: ["https://www.googleapis.com/auth/drive.readonly"],
      required_apis: ["Google Drive API"],
    },
  ],
};

describe("connector OAuth app setup", () => {
  beforeEach(() => apiFetchMock.mockReset());

  it("finds the app a connector signs in through and whether it is ready", () => {
    expect(findOAuthApp([GOOGLE], "google_drive")).toBe(GOOGLE);
    expect(findOAuthApp([GOOGLE], "notion")).toBeNull();
    expect(isOAuthAppReady(GOOGLE)).toBe(false);
    expect(
      isOAuthAppReady({ ...GOOGLE, status: "ready_deployment_client" }),
    ).toBe(true);
  });

  it("asks for the project's tenant, or the caller's own without a project", async () => {
    apiFetchMock.mockResolvedValue({ apps: [] });
    await fetchOAuthApps("p-1");
    await fetchOAuthApps(null);
    expect(apiFetchMock.mock.calls.map((call) => call[0])).toEqual([
      "/connectors/oauth/apps?project_id=p-1",
      "/connectors/oauth/apps",
    ]);
  });

  it("saves both halves in one request", async () => {
    apiFetchMock.mockResolvedValue(GOOGLE);
    await saveOAuthClient("gmail", {
      project_id: null,
      client_id: "id",
      client_secret: "secret",
    });
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/connectors/oauth/gmail/tenant-client",
      {
        method: "PUT",
        body: JSON.stringify({
          project_id: null,
          client_id: "id",
          client_secret: "secret",
        }),
      },
    );
  });

  it("shows every redirect URI, API, and scope to register", () => {
    const html = renderToStaticMarkup(<OAuthAppInstructions app={GOOGLE} />);
    expect(html).toContain(GOOGLE.console_url);
    expect(html).toContain(GOOGLE.connectors[0].redirect_uri);
    expect(html).toContain(GOOGLE.connectors[1].redirect_uri);
    expect(html).toContain("Gmail API, Google Drive API");
    expect(html).toContain("https://www.googleapis.com/auth/drive.readonly");

    const text = oauthAppInstructionsText(GOOGLE);
    expect(text).toContain("1. Create an OAuth client ID");
    expect(text).toContain(GOOGLE.connectors[1].redirect_uri);
  });
});

describe("provider setup screen", () => {
  it("renders instructions and credential fields together", () => {
    const html = renderToStaticMarkup(
      <OAuthAppWalkthrough
        app={GOOGLE}
        connectorType="gmail"
        projectId="project-1"
        onClose={() => {}}
        onSaved={() => {}}
      />,
    );
    expect(html).toContain(GOOGLE.connectors[0].redirect_uri);
    expect(html).toContain('aria-label="Client ID"');
    expect(html).toContain('aria-label="Client secret"');
    expect(html).toContain('type="password"');
    expect(html).toContain('data-testid="oauth-app-save"');
    expect(html).not.toContain("oauth-app-review");
  });
});

it("routes a shared registration to the platform endpoint", async () => {
  apiFetchMock.mockResolvedValue(GOOGLE);
  await saveOAuthClient(
    "gmail",
    {
      project_id: null,
      client_id: "id",
      client_secret: "secret",
    },
    "platform",
  );
  expect(apiFetchMock).toHaveBeenCalledWith(
    "/connectors/oauth/gmail/platform-client",
    {
      method: "PUT",
      body: JSON.stringify({
        project_id: null,
        client_id: "id",
        client_secret: "secret",
      }),
    },
  );
  const html = renderToStaticMarkup(
    <OAuthAppWalkthrough
      app={{ ...GOOGLE, configuration_scope: "platform" }}
      connectorType="gmail"
      projectId="project-1"
      onClose={() => {}}
      onSaved={() => {}}
    />,
  );
  expect(html).toContain("Applies to all organisations");
});

it("renders QuickBooks environment selector and forwards sandbox on save", async () => {
  const quickbooks: OAuthAppSetup = {
    secret_namespace: "oauth.quickbooks",
    app_name: "Intuit QuickBooks",
    console_url: "https://developer.intuit.com/workspaces",
    steps: ["Add redirect URI."],
    status: "needs_client",
    connectors: [
      {
        connector_type: "quickbooks",
        display_name: "QuickBooks Online",
        redirect_uri:
          "https://lodge.example.org/api/connectors/oauth/quickbooks/callback",
        scopes: ["com.intuit.quickbooks.accounting"],
        required_apis: [],
      },
    ],
  };
  const qbHtml = renderToStaticMarkup(
    <OAuthAppWalkthrough
      app={quickbooks}
      connectorType="quickbooks"
      projectId="project-1"
      onClose={() => {}}
      onSaved={() => {}}
    />,
  );
  expect(qbHtml).toContain('data-testid="oauth-app-environment"');
  expect(qbHtml).toContain("Sandbox (Intuit Developer)");

  const gmailHtml = renderToStaticMarkup(
    <OAuthAppWalkthrough
      app={GOOGLE}
      connectorType="gmail"
      projectId="project-1"
      onClose={() => {}}
      onSaved={() => {}}
    />,
  );
  expect(gmailHtml).not.toContain('data-testid="oauth-app-environment"');

  apiFetchMock.mockResolvedValue(quickbooks);
  await saveOAuthClient("quickbooks", {
    project_id: "project-1",
    client_id: "sb-id",
    client_secret: "sb-secret",
    environment: "sandbox",
  });
  expect(apiFetchMock).toHaveBeenCalledWith(
    "/connectors/oauth/quickbooks/tenant-client",
    {
      method: "PUT",
      body: JSON.stringify({
        project_id: "project-1",
        client_id: "sb-id",
        client_secret: "sb-secret",
        environment: "sandbox",
      }),
    },
  );
});
