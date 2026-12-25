import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AppIdeFrame } from "./AppIdeFrame";
import { safeIdeLaunchUrl } from "./appIdeModel";

const session = {
  id: "session-1",
  launch_url: "https://ide.example.test/editor/session-1?token=secret",
  expires_at: "2030-01-01T00:00:00Z",
  workspace_revision: 4,
};

describe("AppIdeFrame", () => {
  it("embeds an isolated cross-origin editor without sending a referrer", () => {
    const markup = renderToStaticMarkup(
      <AppIdeFrame
        appName="Operations"
        session={session}
        colorScheme="dark"
        onLoad={() => undefined}
        onError={() => undefined}
      />,
    );
    expect(markup).toContain("https://ide.example.test/editor/session-1?token=secret");
    expect(markup).toContain('title="Operations editor"');
    expect(markup).toContain('referrerPolicy="no-referrer"');
    expect(markup).toContain('color-scheme:dark');
    expect(markup).toContain("allow-same-origin");
    expect(markup).toContain("allow-scripts");
  });

  it("rejects executable and credential-bearing launch URLs", () => {
    expect(safeIdeLaunchUrl("javascript:alert(1)")).toBeNull();
    expect(safeIdeLaunchUrl("https://user:pass@ide.example.test/session")).toBeNull();
    expect(
      safeIdeLaunchUrl(
        "https://lodge.example.test/session",
        "https://lodge.example.test",
      ),
    ).toBeNull();
    expect(safeIdeLaunchUrl("https://ide.example.test/session")).toBe(
      "https://ide.example.test/session",
    );
    expect(safeIdeLaunchUrl("http://ide.example.test/session")).toBeNull();
    expect(safeIdeLaunchUrl("http://127.0.0.1:8091/session")).toBe(
      "http://127.0.0.1:8091/session",
    );
  });
});
