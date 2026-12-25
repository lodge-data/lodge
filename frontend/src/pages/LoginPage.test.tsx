import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  signupLink: null as string | null,
  search: "",
  requestedReturnPath: "",
}));

vi.mock("react-router-dom", () => ({
  Link: ({ children }: { children: unknown }) => children,
  Navigate: () => null,
  useLocation: () => ({ search: controls.search, state: null }),
  useNavigate: () => vi.fn(),
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({
    user: null,
    loading: false,
    login: vi.fn(),
    verifyMfa: vi.fn(),
  }),
}));
vi.mock("@/hooks/useBranding", () => ({
  useBrandingState: () => ({ branding: null, error: null }),
}));
vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (message: string | { defaultMessage: string }) =>
      typeof message === "string" ? message : message.defaultMessage,
    locale: "en",
    setAnonymousLocale: vi.fn(),
  }),
}));
vi.mock("@/components/Brand", () => ({ Brand: () => null }));
vi.mock("@/components/i18n/LocaleSelect", () => ({ LocaleSelect: () => null }));
vi.mock("@/pages/agentSignupLink", () => ({
  useAgentSignupLink: (returnPath: string) => {
    controls.requestedReturnPath = returnPath;
    return controls.signupLink;
  },
}));

import { LoginPage } from "./LoginPage";

describe("LoginPage signup link for AI-app sign-ins", () => {
  beforeEach(() => {
    controls.signupLink = null;
    controls.requestedReturnPath = "";
    controls.search = "";
  });

  it("offers signup when an AI app sent the person to connect", () => {
    const next =
      "/oauth/authorize?client_id=lmc_1&redirect_uri=https%3A%2F%2Fclaude.ai%2Fcb";
    controls.search = `?next=${encodeURIComponent(next)}`;
    controls.signupLink =
      "https://joinlodge.com/signup.html?utm_source=ai-agent&utm_medium=claude.ai";

    const html = renderToStaticMarkup(<LoginPage />);

    expect(controls.requestedReturnPath).toBe(next);
    expect(html).toContain("Create a free account");
    expect(html).toContain(
      'href="https://joinlodge.com/signup.html?utm_source=ai-agent&amp;utm_medium=claude.ai"',
    );
    expect(html).toContain("connect again from your AI app");
  });

  it("shows no signup link on an ordinary sign-in", () => {
    const html = renderToStaticMarkup(<LoginPage />);
    expect(html).not.toContain("Create a free account");
  });
});
