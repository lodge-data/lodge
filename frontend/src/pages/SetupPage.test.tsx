// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

(
  globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

const refreshMock = vi.fn(async () => undefined);

vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({
    user: null,
    loading: false,
    login: vi.fn(),
    verifyMfa: vi.fn(),
    refresh: refreshMock,
  }),
}));
vi.mock("@/hooks/useBranding", () => ({
  useBranding: () => null,
  useBrandingState: () => ({ branding: null, error: null }),
}));

let root: Root | null = null;
let container: HTMLDivElement | null = null;

beforeEach(() => {
  vi.resetModules();
  refreshMock.mockClear();
});

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
  root = null;
  container = null;
  vi.unstubAllGlobals();
});

describe("First-run SetupPage", () => {
  it("renders the admin creation form when needs_setup is true", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ needs_setup: true })),
    );
    const { SetupPage } = await import("./SetupPage");
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () => {
      root!.render(
        <MemoryRouter initialEntries={["/setup"]}>
          <Routes>
            <Route path="/setup" element={<SetupPage />} />
            <Route path="/login" element={<div>Login Target</div>} />
          </Routes>
        </MemoryRouter>,
      );
    });

    expect(container.textContent).toContain("Set up Lodge");
    expect(container.textContent).toContain("Create admin account");
    expect(container.querySelector('input[type="email"]')).not.toBeNull();
    expect(container.querySelector('input[type="password"]')).not.toBeNull();
    // Opened without the logged link, the page asks for the code.
    expect(
      container.querySelector('input[aria-label="Setup code"]'),
    ).not.toBeNull();
  });

  it("redirects /setup to /login once setup is already completed", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ needs_setup: false })),
    );
    const { SetupPage } = await import("./SetupPage");
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () => {
      root!.render(
        <MemoryRouter initialEntries={["/setup"]}>
          <Routes>
            <Route path="/setup" element={<SetupPage />} />
            <Route path="/login" element={<div>Login Target</div>} />
          </Routes>
        </MemoryRouter>,
      );
    });

    expect(container.textContent).toContain("Login Target");
  });

  it("redirects /login to /setup when needs_setup is true", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/auth/setup/status")) {
          return Response.json({ needs_setup: true });
        }
        return Response.json({
          oidc_enabled: false,
          provider_name: null,
          microsoft_enabled: false,
          google_enabled: false,
        });
      }),
    );
    const { LoginPage } = await import("./LoginPage");
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () => {
      root!.render(
        <MemoryRouter initialEntries={["/login"]}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/setup" element={<div>Setup Target</div>} />
          </Routes>
        </MemoryRouter>,
      );
    });

    expect(container.textContent).toContain("Setup Target");
  });

  it("submits initial admin details to /api/auth/setup and refreshes auth", async () => {
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.includes("/api/auth/setup/status")) {
          return Response.json({ needs_setup: true });
        }
        if (url.includes("/api/auth/setup") && init?.method === "POST") {
          return Response.json(
            {
              user_id: "u-1",
              email: "founder@acme.io",
              display_name: "Jane Founder",
              is_admin: true,
              tenant_id: null,
              force_password_change: false,
            },
            { status: 201 },
          );
        }
        return Response.json({});
      },
    );
    vi.stubGlobal("fetch", fetchMock);
    const { SetupPage } = await import("./SetupPage");
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () => {
      root!.render(
        <MemoryRouter initialEntries={["/setup#code=abc123"]}>
          <Routes>
            <Route path="/setup" element={<SetupPage />} />
            <Route path="/" element={<div>Workspace Home</div>} />
          </Routes>
        </MemoryRouter>,
      );
    });

    expect(container.querySelector('input[aria-label="Setup code"]')).toBeNull();

    const setValue = (selector: string, value: string) => {
      const el = container!.querySelector(selector) as HTMLInputElement;
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };

    await act(async () => {
      setValue('input[aria-label="Organization name"]', "Acme Mfg");
      setValue('input[aria-label="Your name"]', "Jane Founder");
      setValue('input[type="email"]', "founder@acme.io");
      setValue('input[type="password"]', "strong-password-123");
    });

    const form = container.querySelector("form")!;
    await act(async () => {
      form.dispatchEvent(
        new Event("submit", { bubbles: true, cancelable: true }),
      );
    });

    const postCall = fetchMock.mock.calls.find(
      ([url, init]) =>
        String(url).includes("/auth/setup") && init?.method === "POST",
    );
    expect(postCall).toBeDefined();
    expect(JSON.parse(String(postCall?.[1]?.body))).toEqual({
      organization_name: "Acme Mfg",
      display_name: "Jane Founder",
      email: "founder@acme.io",
      password: "strong-password-123",
      setup_code: "abc123",
    });
    expect(refreshMock).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain("Workspace Home");
  });

  it("asks for the code again when the server refuses the one in the link", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        String(input).includes("/api/auth/setup/status")
          ? Response.json({ needs_setup: true })
          : Response.json(
              { detail: "The setup code is missing or wrong." },
              { status: 403 },
            ),
      ),
    );
    const { SetupPage } = await import("./SetupPage");
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () => {
      root!.render(
        <MemoryRouter initialEntries={["/setup#code=stale"]}>
          <Routes>
            <Route path="/setup" element={<SetupPage />} />
          </Routes>
        </MemoryRouter>,
      );
    });
    await act(async () => {
      container!
        .querySelector("form")!
        .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });

    expect(container.textContent).toContain(
      "The setup code is missing or wrong.",
    );
    expect(
      container.querySelector('input[aria-label="Setup code"]'),
    ).not.toBeNull();
    expect(refreshMock).not.toHaveBeenCalled();
  });
});
