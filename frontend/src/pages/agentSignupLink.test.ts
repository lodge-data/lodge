import { describe, expect, it } from "vitest";
import { connectingAppHost, withConnectingApp } from "@/pages/agentSignupLink";

function consentPath(redirectUri: string): string {
  return `/oauth/authorize?${new URLSearchParams({
    client_id: "c1",
    redirect_uri: redirectUri,
    response_type: "code",
  })}`;
}

describe("connectingAppHost", () => {
  it("names the AI app a connection request returns to", () => {
    expect(connectingAppHost(consentPath("https://claude.ai/api/mcp/auth_callback"))).toBe(
      "claude.ai",
    );
    expect(connectingAppHost(consentPath("http://localhost:33418/callback"))).toBe("localhost");
  });

  it("is null for any other sign-in", () => {
    expect(connectingAppHost("/")).toBeNull();
    expect(connectingAppHost("/projects/p1")).toBeNull();
    expect(connectingAppHost("/oauth/authorize")).toBeNull();
    expect(connectingAppHost("/oauth/authorize?client_id=c1")).toBeNull();
    expect(connectingAppHost(consentPath("not a url"))).toBeNull();
  });
});

describe("withConnectingApp", () => {
  it("keeps the deployment's parameters and records the app", () => {
    expect(
      withConnectingApp(
        "https://joinlodge.com/signup.html?utm_source=ai-agent&use_case=mill-power",
        "chatgpt.com",
      ),
    ).toBe(
      "https://joinlodge.com/signup.html?utm_source=ai-agent&use_case=mill-power&utm_medium=chatgpt.com",
    );
  });
});
