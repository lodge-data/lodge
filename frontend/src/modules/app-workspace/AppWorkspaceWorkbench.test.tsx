import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { AppWorkspaceWorkbench } from "./AppWorkspaceWorkbench";
import type { AppBuildState, AppIdeSession } from "./types";
import { BLOCKED_REVIEW } from "./writeback-review/testReviews";

// Covered by AppPublishControl.test.tsx; it fetches its own publication state.
vi.mock("./AppPublishControl", () => ({ AppPublishControl: () => null }));

vi.mock("./AppIdeFrame", () => ({
  AppIdeFrame: ({
    session,
    colorScheme,
  }: {
    session: { id: string };
    colorScheme: "light" | "dark";
  }) => (
    <div data-testid="app-ide" data-color-scheme={colorScheme}>
      {session.id}
    </div>
  ),
}));

const workspace = {
  id: "app-1",
  project_id: "project-1",
  name: "Operations app",
  description: null,
  source_files: { "src/App.tsx": "export default function App() {}" },
  source_directories: ["src"],
  writeback_warnings: ["Check the source."],
  writeback_review: BLOCKED_REVIEW,
  dependencies: {},
  revision: 1,
};

const ideSession: AppIdeSession = {
  id: "session-1",
  launch_url: "https://editor.example/session-1",
  expires_at: "2030-01-01T00:00:00Z",
  workspace_revision: 1,
};

function render(
  build: AppBuildState,
  view: "code" | "preview" = "preview",
  ide: {
    session?: AppIdeSession | null;
    loading?: boolean;
    error?: string | null;
  } = {},
  canEdit = true,
  presentation: "workbench" | "app" = "workbench",
  previewFailedToOpen = false,
): string {
  const session = ide.session === undefined ? ideSession : ide.session;
  return renderToStaticMarkup(
    <AppWorkspaceWorkbench
      workspace={workspace}
      presentation={presentation}
      ideSession={session}
      ideLoading={ide.loading ?? false}
      ideReady={session !== null}
      ideError={ide.error ?? null}
      colorScheme="dark"
      tone="neutral"
      view={view}
      build={build}
      runId={1}
      runRevision={1}
      previewFailedToOpen={previewFailedToOpen}
      saving={false}
      canEdit={canEdit}
      onViewChange={vi.fn()}
      onRetryIde={vi.fn()}
      onRetryIdeReady={vi.fn()}
      onIdeFrameLoad={vi.fn()}
      onIdeFrameError={vi.fn()}
      onSave={vi.fn()}
      onReload={vi.fn()}
      onRun={vi.fn()}
      onPreviewError={vi.fn()}
      onPreviewReady={vi.fn()}
      previewReady={false}
      onPreviewDiagnostics={vi.fn()}
      onPreviewContext={vi.fn()}
      onPrivateDependenciesMoved={vi.fn()}
    />,
  );
}

describe("AppWorkspaceWorkbench preview gate", () => {
  it("shows only the running app on the run page", () => {
    const markup = render(
      {
        status: "ready",
        result: { javascript: "export {};", css: "", warnings: [] },
      },
      "preview",
      {},
      true,
      "app",
    );
    expect(markup).toContain("/app-preview-host.html#");
    expect(markup).not.toContain("data-workspace-toolbar");
    expect(markup).not.toContain('aria-label="Code editor"');
    expect(markup).not.toContain('data-testid="app-ide"');
    expect(markup).not.toContain("Rerun");
    expect(markup).not.toContain("Source write-back");
    expect(markup).not.toContain("Edit");
  });

  it("shows build problems to editors only, never to people using the app", () => {
    const build: AppBuildState = {
      status: "ready",
      result: {
        javascript: "export {};",
        css: "",
        warnings: ["Unused import."],
      },
    };
    expect(render(build)).toContain("Unused import.");
    expect(render(build, "preview", {}, false)).not.toContain("Problems");
    expect(render(build, "preview", {}, true, "app")).not.toContain("Problems");
  });

  it("offers another try when the app never opened", () => {
    const build: AppBuildState = {
      status: "ready",
      result: { javascript: "export {};", css: "", warnings: [] },
    };
    const failed = render(build, "preview", {}, false, "app", true);
    expect(failed).toContain("This app did not open.");
    expect(failed).toContain("Try again");
    expect(render(build, "preview", {}, false, "app")).not.toContain(
      "This app did not open.",
    );
  });

  it("does not expose the app editor to a read-only principal", () => {
    const markup = render({ status: "idle" }, "preview", {}, false);

    expect(markup).not.toContain("Source write-back");
    expect(markup).not.toContain("Edit");
    expect(markup).not.toContain('aria-label="Code editor"');
  });

  it("uses the full workbench body for the IDE in edit mode", () => {
    const markup = render({ status: "idle" }, "code");
    expect(markup).toContain(
      'aria-label="Source write-back: Edits to 1 field don’t reach its spreadsheet yet."',
    );
    expect(markup).not.toContain("Check the source.");
    expect(markup).toContain('aria-label="Code editor"');
    expect(markup).not.toContain('aria-label="App preview"');
    expect(markup).toContain('data-testid="app-ide"');
    expect(markup).toContain("session-1");
    expect(markup).toContain('data-color-scheme="dark"');
  });

  it("keeps the IDE mounted while preview occupies the visible body", () => {
    const markup = render({ status: "idle" });
    expect(markup).toContain('aria-label="App preview"');
    expect(markup).toContain(
      'aria-label="Source write-back: Edits to 1 field don’t reach its spreadsheet yet."',
    );
    expect(markup).not.toContain("Check the source.");
    expect(markup).toContain('aria-label="Code editor"');
    expect(markup).toContain('aria-hidden="true"');
    expect(markup).toContain('data-testid="app-ide"');
    expect(markup).not.toContain("app-preview-host.html");
    expect(markup).toContain("Run this revision");
    expect(markup).toContain("Edit");
    expect(markup).toContain("invoke governed actions");
  });

  it("mounts the sandboxed fixed preview host only for a ready build", () => {
    const markup = render({
      status: "ready",
      result: { javascript: "export {};", css: "", warnings: [] },
    });
    expect(markup).toContain("/app-preview-host.html#");
    expect(markup).toContain(
      'sandbox="allow-scripts allow-forms allow-downloads"',
    );
    expect(markup).toContain('allow="clipboard-write"');
    expect(markup).toContain('data-testid="app-ide"');
    // Apps present approvals themselves; no host button sits over them.
    expect(markup).not.toContain('aria-label="Needs your OK"');
  });

  it("can rerun the saved revision without starting an editor session", () => {
    const markup = render(
      {
        status: "ready",
        result: { javascript: "export {};", css: "", warnings: [] },
      },
      "preview",
      { session: null, loading: false },
    );
    const rerunButton = markup
      .split("<button")
      .find((fragment) => fragment.includes("Rerun</button>"));
    expect(rerunButton).toBeDefined();
    expect(rerunButton).not.toContain('disabled=""');
  });

  it("offers a restart after an expired session", () => {
    const markup = render({ status: "idle" }, "code", {
      session: null,
      error: "The app editor session expired.",
    });
    expect(markup).toContain("The app editor session expired.");
    expect(markup).toContain("Restart editor");
    expect(markup).toContain('disabled=""');
  });

  it("retries readiness without replacing a still-active session", () => {
    const markup = render({ status: "idle" }, "code", {
      error: "The app editor did not become ready in time.",
    });
    expect(markup).toContain('data-testid="app-ide"');
    expect(markup).toContain("Retry connection");
    expect(markup).not.toContain("Restart editor");
  });
});
