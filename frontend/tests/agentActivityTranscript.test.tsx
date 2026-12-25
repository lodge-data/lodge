// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  AgentActivityEntryList,
  type ActivityEntry,
} from "@/modules/agent-activity/AgentActivityTranscript";

const humanize = (name: string) => name.replace(/_/g, " ");

const render = (entries: ActivityEntry[]) =>
  renderToStaticMarkup(
    <AgentActivityEntryList entries={entries} humanizeToolName={humanize} />,
  );

(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

/** The row's markup after a reader opens its details, which mount only then. */
const renderOpened = (entries: ActivityEntry[]) => {
  const host = document.createElement("div");
  const root = createRoot(host);
  act(() =>
    root.render(
      <AgentActivityEntryList entries={entries} humanizeToolName={humanize} />,
    ),
  );
  act(() =>
    host
      .querySelector<HTMLButtonElement>('[aria-label="Expand tool details"]')!
      .click(),
  );
  const html = host.innerHTML;
  act(() => root.unmount());
  return html;
};

describe("AgentActivityEntryList", () => {
  it("marks an active tool row as running, with nothing to expand yet", () => {
    const html = render([
      {
        kind: "tool",
        id: "call-running",
        tool: "query_workflow_automation",
        input: { action: "get_run" },
      },
    ]);

    expect(html).toContain("Running");
    expect(html).not.toContain('aria-label="Expand tool details"');
  });

  it("renders tool activity as readable cards with a code block and preview", () => {
    const html = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "control_document_workspace",
        input: {
          action: "native_replace",
          code: "print('patch document')",
        },
        result: {
          status: "rendered",
          page_count: 18,
          workspace: {
            name: "Audit report",
            materialized_text: "Rendered audit report preview",
          },
        },
        isError: false,
      },
    ]);

    expect(html).toContain("control document workspace");
    // Success is the default, so a finished step carries no badge.
    expect(html).not.toContain("Done");
    expect(html).toContain('aria-expanded="true"');
    expect(html).toContain('aria-label="Collapse tool details"');
    // Code is shown in a syntax-highlighted block labelled by language.
    expect(html).toContain("Python");
    expect(html).toContain("patch document");
    expect(html).toContain("Output");
    expect(html).toContain("Rendered audit report preview");
    // No raw JSON dump, and the action reads as words.
    expect(html).not.toContain("native_replace");
    expect(html).not.toContain("Technical details");
  });

  it("labels SQL snippets so they render as a SQL block", () => {
    const html = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "query_project_table",
        input: { sql: "SELECT id FROM accounts WHERE active = true" },
        result: { status: "ok" },
        isError: false,
      },
    ]);

    expect(html).toContain("SQL");
  });

  it("shows shell purpose, with the command and its output in the details", () => {
    const html = renderOpened([
      {
        kind: "tool",
        id: "shell-1",
        tool: "execute_shell",
        input: {
          command:
            'lodge call control_workflow_automation --json \'{"action":"get_run","run_id":"run-1"}\'',
        },
        result: {
          ok: true,
          returncode: 0,
          stdout_preview: "one run active",
        },
        isError: false,
      },
    ]);

    expect(html).toContain("Inspect pipeline run");
    expect(html).toContain('aria-expanded="true"');
    expect(html).not.toContain("<details");
    expect(html).toContain("lodge call control_workflow_automation");
    expect(html).toContain("one run active");
    expect(html).not.toContain("Ran shell command");
  });

  it("labels search queries as plain Query blocks, never SQL", () => {
    const html = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "search_documents",
        input: { query: "select committee weekly audit findings" },
        result: { status: "ok" },
        isError: false,
      },
    ]);

    expect(html).toContain("Query");
    expect(html).toContain("select committee weekly audit findings");
    expect(html).not.toContain(">SQL<");
  });

  it("labels run_python staged SQL as SQL and code as Python", () => {
    const stagedHtml = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "run_python",
        input: {
          action: "stage_query",
          sql: "SELECT name FROM people ORDER BY name",
        },
        result: { status: "ok" },
        isError: false,
      },
    ]);
    expect(stagedHtml).toContain("SQL");

    const runHtml = renderOpened([
      {
        kind: "tool",
        id: "call-2",
        tool: "run_python",
        input: { action: "run", code: "rows = 4" },
        result: { status: "ok" },
        isError: false,
      },
    ]);
    expect(runHtml).toContain("Python");
  });

  it("detects SQL from content even under a generic code key", () => {
    const html = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "run_query",
        input: { code: "SELECT source_family, total_rows FROM ingest_summary" },
        result: { status: "ok" },
        isError: false,
      },
    ]);

    expect(html).toContain("SQL");
    expect(html).not.toContain("Python");
  });

  it("mutes blocked retryable tool results without leaking routing fields", () => {
    const html = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "build_workspace_asset",
        result: {
          blocked: true,
          retryable: true,
          message:
            "trigger 'schedule' missing required config keys: ['schedule']",
          render_hint: "workflow_automation_blocker",
          active_tab_id: "tab-123",
          conversation_id: "conversation-123",
        },
        isError: false,
      },
    ]);

    expect(html).toContain("Retrying");
    expect(html).toContain("Tool call failed, retrying:");
    expect(html).toContain(
      "trigger 'schedule' missing required config keys",
    );
    expect(html).not.toContain("Needs attention");
    expect(html).not.toContain("Needs review:");
    expect(html).not.toContain("workflow_automation_blocker");
    expect(html).not.toContain("active tab id");
    expect(html).not.toContain("conversation id");
  });

  it("renders compact table previews without raw row payloads or ids", () => {
    const html = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "run_query",
        result: {
          kind: "artifact_summary",
          row_count: 2,
          columns: ["account", "amount", "source_asset_id"],
          rows: [
            { account: "Cash", amount: 1200, source_asset_id: "asset-secret" },
            {
              account: "Revenue",
              amount: 900,
              source_asset_id: "asset-secret",
            },
          ],
          project_id: "project-secret",
        },
        isError: false,
      },
    ]);

    expect(html).toContain("Table preview");
    expect(html).toContain("2 rows");
    expect(html).toContain("Cash");
    expect(html).toContain("Revenue");
    expect(html).not.toContain("artifact_summary");
    expect(html).not.toContain("project-secret");
    expect(html).not.toContain("asset-secret");
  });

  it("renders rendered page images as image previews", () => {
    const png =
      "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk";
    const html = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "control_document_workspace",
        result: {
          render_hint: "document_workspace_render_check",
          status: "rendered",
          page_count: 1,
          page_images: [png],
        },
        isError: false,
      },
    ]);

    expect(html).toContain("Preview");
    expect(html).toContain("<img");
    expect(html).toContain("data:image/png;base64,");
  });

  it("uses bounded document previews from top-level materialized text", () => {
    const html = renderOpened([
      {
        kind: "tool",
        id: "call-1",
        tool: "create_deliverable",
        result: {
          materialized_text:
            "Executive summary\n\nEvidence-backed report body.",
          asset_id: "asset-secret",
        },
        isError: false,
      },
    ]);

    expect(html).toContain("Output");
    expect(html).toContain("Evidence-backed report body.");
    expect(html).not.toContain("asset-secret");
  });

  it("suppresses bare status acknowledgements from summaries", () => {
    const html = render([
      {
        kind: "tool",
        id: "call-1",
        tool: "update_plan",
        input: { explanation: "Outline the steps" },
        result: { status: "ok" },
        isError: false,
      },
    ]);

    expect(html).not.toContain("status: ok");
  });

  it("collapses completed thinking to a readable preview", () => {
    const html = render([
      {
        kind: "thinking",
        id: "t-1",
        text: "Checking the rendered page for accuracy.",
      },
    ]);

    expect(html).toContain("Checking the rendered page for accuracy.");
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("Expand thinking");
    expect(html).not.toContain("lodge-thinking-shimmer");
  });
});
