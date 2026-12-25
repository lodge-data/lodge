// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ConnectorTypeSpec } from "@/api/types";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("@/lib/i18n", async (original) => ({
  ...(await original<typeof import("@/lib/i18n")>()),
  defineSourceText: (text: string) => text,
}));
import { ConnectionCredentialsDialog } from "./ConnectionCredentialsDialog";

const spec = {
  connector_type: "http_dataset",
  display_name: "HTTP Dataset",
  supports_oauth: false,
  config_schema: {
    type: "object",
    properties: {
      auth_type: { type: "string" },
      auth_header_name: { type: "string", title: "Auth header name" },
      auth_value_prefix: { type: "string", title: "Auth header value prefix" },
    },
  },
  credentials_schema: {
    type: "object",
    properties: { api_key: { type: "string", title: "API key / token" } },
  },
  auth: {
    selector: "auth_type",
    schemes: {
      none: {
        title: "No sign-in",
        settings: [],
        optional_settings: [],
        credentials: [],
      },
      api_key_header: {
        title: "API key in a request header",
        settings: ["auth_header_name"],
        optional_settings: ["auth_value_prefix"],
        credentials: ["api_key"],
      },
    },
  },
} as unknown as ConnectorTypeSpec;

const status = {
  connector_id: "c1",
  connector_type: "http_dataset",
  sign_in: "fields",
  can_edit: true,
  edit_blocked_reason: null,
  saved: ["api_key"],
  unreadable: false,
  auth_settings: { auth_type: "api_key_header", auth_header_name: "X-API-Key" },
  last_problem:
    "The API key was rejected. Check that it is correct and still active.",
};

let root: Root;
let host: HTMLDivElement;

beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  apiFetch.mockReset();
});
afterEach(() => {
  act(() => root.unmount());
  document.body.innerHTML = "";
});

async function open(
  props: Partial<Parameters<typeof ConnectionCredentialsDialog>[0]> = {},
) {
  const handlers = {
    onClose: vi.fn(),
    onSaved: vi.fn(),
    onManageAccounts: vi.fn(),
  };
  await act(async () => {
    root.render(
      <ConnectionCredentialsDialog
        connectorId="c1"
        name="Court Players"
        spec={spec}
        {...handlers}
        {...props}
      />,
    );
  });
  return handlers;
}

function typeInto(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )!.set!;
  act(() => {
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

function button(label: string): HTMLButtonElement {
  const found = [...document.querySelectorAll("button")].find(
    (item) => item.textContent === label,
  );
  if (!found) throw new Error(`no button ${label}`);
  return found;
}

describe("ConnectionCredentialsDialog", () => {
  it("replaces a saved key write-only, tests it, and explains a rejection", async () => {
    apiFetch.mockResolvedValueOnce(status);
    const handlers = await open();
    expect(document.body.textContent).toContain(
      "Last problem: The API key was rejected",
    );
    expect(document.body.textContent).toContain("Saved");
    const secret = document.querySelector<HTMLInputElement>(
      'input[type="password"]',
    )!;
    expect(secret.value).toBe("");
    expect(secret.placeholder).toBe("Saved. Type a new value to replace it.");

    typeInto(secret, "new-key");
    apiFetch
      .mockResolvedValueOnce({
        connection_test: {
          ok: false,
          tested: true,
          kind: "auth_revoked",
          message:
            "The API key was rejected. Check that it is correct and still active.",
          detail: "Client error '401 Unauthorized'",
        },
      })
      .mockResolvedValueOnce(status);
    await act(async () => {
      button("Save and test").click();
    });

    const [path, init] = apiFetch.mock.calls[1];
    expect(path).toBe("/connectors/c1/credentials");
    expect(JSON.parse(init.body)).toEqual({
      credentials: { api_key: "new-key" },
      keep_existing: true,
    });
    expect(handlers.onSaved).toHaveBeenCalledTimes(1);
    expect(document.querySelector('[role="alert"]')!.textContent).toContain(
      "The API key was rejected",
    );
    expect(
      document.querySelector<HTMLInputElement>('input[type="password"]')!.value,
    ).toBe("");
  });

  it("says when the connection works", async () => {
    apiFetch.mockResolvedValueOnce(status);
    await open();
    typeInto(
      document.querySelector<HTMLInputElement>('input[type="password"]')!,
      "k2",
    );
    apiFetch
      .mockResolvedValueOnce({
        connection_test: {
          ok: true,
          tested: true,
          kind: null,
          message: null,
          detail: null,
        },
      })
      .mockResolvedValueOnce({ ...status, last_problem: null });
    await act(async () => {
      button("Save and test").click();
    });
    expect(document.body.textContent).toContain("Saved. The connection works.");
    expect(button("Done")).toBeTruthy();
  });

  it("blocks saving a required field left empty, before any request", async () => {
    apiFetch.mockResolvedValueOnce({ ...status, saved: [] });
    await open();
    await act(async () => {
      button("Save and test").click();
    });
    expect(apiFetch).toHaveBeenCalledTimes(1);
    expect(document.querySelector('[role="alert"]')!.textContent).toBe(
      "Enter the API key / token.",
    );
  });

  it("shows a reader the state without a way to change it", async () => {
    apiFetch.mockResolvedValueOnce({
      ...status,
      can_edit: false,
      saved: [],
      edit_blocked_reason:
        "Only the connection owner can change its credentials or access.",
    });
    await open();
    expect(document.body.textContent).toContain("Only the connection owner");
    expect(
      document.querySelector<HTMLInputElement>('input[type="password"]')!
        .disabled,
    ).toBe(true);
    expect(() => button("Save and test")).toThrow();
  });

  it("sends provider sign-in to the accounts manager", async () => {
    apiFetch.mockResolvedValueOnce({ ...status, sign_in: "provider" });
    const handlers = await open({ spec: { ...spec, display_name: "Gmail" } });
    expect(document.body.textContent).toContain("signs in through Gmail");
    act(() => button("Manage accounts").click());
    expect(handlers.onManageAccounts).toHaveBeenCalledTimes(1);
  });
});
