// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AdminConnector, ConnectorTypeSpec } from "@/api/types";

const mocks = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({
  apiFetch: mocks.apiFetch,
  ApiRequestError: class extends Error {
    detail?: string;
  },
}));

import { CredentialsStep, OptionalKeyDetails } from "./SavedKeyChoice";
import { useSavedKeyChoice, type SavedKeySource } from "./useSavedKeyChoice";
import { useConnectorSetup } from "./useConnectorSetup";
import type { AddConnectorCreatePayload } from "./types";

const keyed = {
  connector_type: "courtlistener_recap",
  display_name: "CourtListener",
  documentation_url: null,
  config_schema: { type: "object", properties: {} },
  credentials_schema: {
    type: "object",
    required: ["api_token"],
    properties: { api_token: { type: "string", title: "API token" } },
  },
  supports_oauth: false,
  oauth_provider_key: null,
  features: {},
  handler_categories: [],
  has_connection_setup: false,
  has_eligibility_check: false,
  write_record_types: [],
} as unknown as ConnectorTypeSpec;

const optionalKey = {
  ...keyed,
  connector_type: "http_dataset",
  display_name: "HTTP Dataset",
  credentials_schema: {
    type: "object",
    properties: { api_key: { type: "string", title: "API key or token" } },
  },
} as unknown as ConnectorTypeSpec;

function source(overrides: Partial<SavedKeySource>): SavedKeySource {
  return {
    id: "source",
    connector_type: "courtlistener_recap",
    display_name: "Source",
    status: "active",
    account_id: null,
    ...overrides,
  };
}

const sharedAccount = {
  id: "account-1",
  display_name: "Team key",
  connector_type: "courtlistener_recap",
  status: "active",
  is_owner: true,
  resource_config: {},
  audience: "projects" as const,
  project_ids: ["project-1"],
  allowed_actions: ["read"],
  background_enabled: true,
};

function serve(connectors: SavedKeySource[], spec = keyed) {
  mocks.apiFetch.mockImplementation(async (path: string) => {
    if (path === "/connectors/types") return [spec];
    if (path.startsWith("/connectors/accounts"))
      return {
        accounts: [sharedAccount],
        can_share_tenant: false,
        policy: {
          allow_personal: true,
          allow_sharing: true,
          allow_writes: true,
          allow_background: true,
        },
        supported_actions: {},
      };
    if (path.startsWith("/connectors?project_id=")) return connectors;
    throw new Error(`unexpected ${path}`);
  });
}

let root: Root;
let element: HTMLDivElement;
beforeEach(() => {
  vi.clearAllMocks();
  element = document.createElement("div");
  document.body.append(element);
  root = createRoot(element);
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
    .IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(async () => {
  await act(async () => root.unmount());
  element.remove();
});

function KeyStep({ spec }: { spec: ConnectorTypeSpec }) {
  const choice = useSavedKeyChoice("project-1", spec, [sharedAccount], true);
  return spec.credentials_schema.required?.length
    ? createElement(CredentialsStep, {
        spec,
        choice,
        value: {},
        onChange: () => undefined,
        errors: {},
      })
    : createElement(OptionalKeyDetails, {
        spec,
        choice,
        value: {},
        onChange: () => undefined,
      });
}

async function mount(spec: ConnectorTypeSpec) {
  await act(async () => root.render(createElement(KeyStep, { spec })));
}

const keyField = () => element.querySelector("#add-connector-credentials-api_token");
const reuseRadio = () =>
  [...element.querySelectorAll("label")]
    .find((label) =>
      label.textContent?.includes("Use a key already saved in this project"),
    )
    ?.querySelector("input");

describe("choosing a saved key", () => {
  it("shows only the key fields when the project has no saved key of this type", async () => {
    serve([
      source({ id: "other-type", connector_type: "github", display_name: "GitHub" }),
      source({ id: "broken", status: "error", display_name: "Broken" }),
    ]);
    await mount(keyed);

    expect(element.textContent).not.toContain("Use a key already saved");
    expect(keyField()).not.toBeNull();
  });

  it("lists every same-type saved key by name and hides the key fields once one is picked", async () => {
    serve([
      source({ id: "b", display_name: "Rates feed" }),
      source({ id: "a", display_name: "Bills feed", account_id: "account-1" }),
      source({ id: "hidden-login", display_name: "Private", account_id: "not-mine" }),
    ]);
    await mount(keyed);

    expect(keyField()).not.toBeNull();
    await act(async () => reuseRadio()?.click());

    const options = [...element.querySelectorAll("select option")].map(
      (option) => option.textContent,
    );
    expect(options).toEqual(["Bills feed", "Rates feed"]);
    expect(keyField()).toBeNull();
    expect(element.textContent).toContain("It is never shown here.");
  });

  it("starts on the only saved key when the type needs one", async () => {
    serve([source({ id: "only", display_name: "Only key" })]);
    await mount(keyed);

    expect(element.querySelector("select")?.value).toBe("only");
    expect(keyField()).toBeNull();
  });

  it("never picks a key on its own for a type that works without one", async () => {
    serve(
      [source({ id: "only", connector_type: "http_dataset", display_name: "Only key" })],
      optionalKey,
    );
    await mount(optionalKey);

    expect(element.querySelector("select")).toBeNull();
    expect(element.querySelector("#optional-credentials-api_key")).not.toBeNull();
  });
});

async function mountSetup() {
  const createConnector = vi.fn(
    async (payload: AddConnectorCreatePayload) =>
      ({ id: "new", display_name: payload.display_name }) as AdminConnector,
  );
  const state: { setup?: ReturnType<typeof useConnectorSetup> } = {};
  function Harness() {
    state.setup = useConnectorSetup({
      projects: [
        { id: "project-1", name: "Project" },
        { id: "project-2", name: "Other project" },
      ],
      initialProjectId: "project-1",
      initialConnectorType: "courtlistener_recap",
      oauthNext: "/here",
      createConnector,
      onClose: () => undefined,
      onCreated: () => undefined,
    });
    return null;
  }
  await act(async () => root.render(createElement(Harness)));
  return { setup: () => state.setup!, createConnector };
}

describe("creating a connector with a saved key", () => {
  it("sends the chosen connection id and no key", async () => {
    serve([
      source({ id: "a", display_name: "Bills feed", account_id: "account-1" }),
      source({ id: "b", display_name: "Rates feed" }),
    ]);
    const { setup, createConnector } = await mountSetup();
    await act(async () => setup().setCredentials({ api_token: "typed-then-abandoned" }));
    await act(async () => setup().savedKey.setReuseId("a"));

    expect(setup().stages).not.toContain("access");
    await act(async () => setup().handleSubmit());

    expect(setup().submitError).toBeNull();
    expect(createConnector).toHaveBeenCalledOnce();
    const payload = createConnector.mock.calls[0][0];
    expect(payload.reuse_credentials_from_connector_id).toBe("a");
    expect(payload.credentials).toEqual({});
    expect(JSON.stringify(payload)).not.toContain("typed-then-abandoned");
  });

  it("sends the typed key and no reuse id when the person types one", async () => {
    serve([source({ id: "a", display_name: "Bills feed" })]);
    const { setup, createConnector } = await mountSetup();
    expect(setup().savedKey.reuseId).toBe("a");
    await act(async () => setup().savedKey.setReuseId(""));
    await act(async () => setup().setCredentials({ api_token: "fresh-token" }));
    await act(async () => setup().handleSubmit());

    const payload = createConnector.mock.calls[0][0];
    expect(payload.reuse_credentials_from_connector_id).toBeUndefined();
    expect(payload.credentials).toEqual({ api_token: "fresh-token" });
  });

  it("keeps a key copied from a project connection inside the project", async () => {
    serve([source({ id: "b", display_name: "Rates feed" })]);
    const { setup, createConnector } = await mountSetup();
    await act(async () =>
      setup().setAccess({
        audience: "tenant",
        project_ids: ["project-1", "project-2"],
        allowed_actions: ["read"],
        background_enabled: false,
      }),
    );

    expect(setup().savedKey.reuseId).toBe("b");
    expect(setup().canShareTenant).toBe(false);
    expect(setup().accessProjects.map((project) => project.id)).toEqual(["project-1"]);
    await act(async () => setup().handleSubmit());

    const payload = createConnector.mock.calls[0][0];
    expect(payload.access).toMatchObject({ audience: "projects", project_ids: ["project-1"] });
  });
});
