// @vitest-environment jsdom
import { act } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import { ApiRequestError } from "@/api/response";
import { click, mount } from "@/components/ui/__tests__/mount";
import { projectIdFromPath } from "./directory/loginIdentity";
import { LoginMismatchHost } from "./LoginMismatchHost";

const network = vi.fn<typeof fetch>();

const REFUSAL = {
  reason: "login_identity_changed",
  message:
    "This key is for Twilio account AC2, but this login is Twilio account AC1. Lodge did not change anything.",
  target_kind: "connector",
  target_id: "c1",
  connector_type: "twilio",
  old_identity: "Twilio account AC1",
  new_identity: "Twilio account AC2",
  pending_id: "held-1",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function answer(url: string, init?: RequestInit): Response {
  if (url.endsWith("/connectors/c1/credentials")) return json({ detail: REFUSAL }, 409);
  if (url.endsWith("/connectors/types"))
    return json([{ connector_type: "twilio", display_name: "Twilio" }]);
  if (url.endsWith("/connectors/c1")) return json({ display_name: "Texts" });
  if (url.endsWith("/connectors/c1/switch-identity") && init?.method === "POST")
    return json({ provider_login: REFUSAL.new_identity });
  return json({ detail: "unexpected" }, 500);
}

beforeEach(() => {
  vi.stubGlobal("fetch", network);
  network.mockImplementation(async (input, init) => answer(String(input), init));
});

afterEach(() => {
  vi.unstubAllGlobals();
  network.mockReset();
});

const dialogs = () => [...document.body.querySelectorAll<HTMLElement>("[role=dialog]")];
const button = (name: string) =>
  [...document.body.querySelectorAll<HTMLButtonElement>("button")].find(
    (item) => item.textContent?.trim() === name,
  );

async function mountHost() {
  await mount(
    <MemoryRouter initialEntries={["/projects/p1/connections"]}>
      <LoginMismatchHost />
    </MemoryRouter>,
  );
}

async function saveKey() {
  await act(async () => {
    await expect(
      apiFetch("/connectors/c1/credentials", {
        method: "POST",
        body: JSON.stringify({ credentials: { account_sid: "AC2" } }),
      }),
    ).rejects.toBeInstanceOf(ApiRequestError);
  });
  // The host looks up the provider and the connection before it opens.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

describe("LoginMismatchHost", () => {
  it("opens the switch-account screen exactly once for a refused key from any call", async () => {
    await mountHost();

    await saveKey();
    await saveKey();

    expect(dialogs()).toHaveLength(1);
    expect(dialogs()[0].textContent).toContain(
      "This Twilio key is for Twilio account AC2, but this connection uses Twilio account AC1",
    );
    expect(dialogs()[0].textContent).toContain("Lodge did not change anything.");
  });

  it("lists what reads through the login and applies the held key on confirm", async () => {
    await mountHost();
    await saveKey();

    await click(button("Switch Twilio account to Twilio account AC2")!);
    expect(dialogs()[0].textContent).toContain("Texts");
    await click(button("Switch to Twilio account AC2")!);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(dialogs()).toHaveLength(0);
    const confirm = network.mock.calls.find(([url]) =>
      String(url).endsWith("/connectors/c1/switch-identity"),
    );
    expect(confirm?.[1]?.body).toBe(JSON.stringify({ pending_id: "held-1" }));
  });

  it("stays closed for other conflicts", async () => {
    network.mockImplementation(async () =>
      json({ detail: { reason: "reduced_access", lost: [] } }, 409),
    );
    await mountHost();

    await act(async () => {
      await expect(apiFetch("/connectors/c1/account", { method: "POST" })).rejects.toBeInstanceOf(
        ApiRequestError,
      );
    });

    expect(dialogs()).toHaveLength(0);
  });
});

describe("projectIdFromPath", () => {
  it("reads the project from the address", () => {
    expect(projectIdFromPath("/projects/p1/connections")).toBe("p1");
    expect(projectIdFromPath("/admin/connectors")).toBeNull();
  });
});
