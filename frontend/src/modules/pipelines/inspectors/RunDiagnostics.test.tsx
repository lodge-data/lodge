import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { ManagedPipelineRunNodeRead } from "../api";
import { RunNodeFailureDetails } from "./RunNodeFailureDetails";
import { RunNodeActivityDetails } from "./RunNodeActivityDetails";
import { RunSummary } from "./TransformInspectorRuntime";

function runNode(
  overrides: Partial<ManagedPipelineRunNodeRead>,
): ManagedPipelineRunNodeRead {
  return {
    id: "node-id",
    run_id: "run-id",
    definition_id: "definition-id",
    project_id: "project-id",
    node_id: null,
    node_key: "transform",
    node_type: "transform",
    status: "failed",
    attempt_count: 4,
    input_fingerprints: {},
    output_assets: [],
    counts: {},
    error_samples: [],
    skipped_reason: null,
    started_at: null,
    completed_at: null,
    created_at: "2026-08-15T00:00:00Z",
    updated_at: "2026-08-15T00:00:00Z",
    ...overrides,
  };
}

describe("pipeline run diagnostics", () => {
  it("renders every failure without exposing internal tracebacks", () => {
    const node = runNode({
      error_samples: Array.from({ length: 5 }, (_, index) => ({
        message: `failure-${index + 1}`,
        traceback: `traceback-${index + 1}`,
      })),
    });

    const markup = renderToStaticMarkup(
      <RunNodeFailureDetails runNode={node} />,
    );

    for (let index = 1; index <= 5; index += 1) {
      expect(markup).toContain(`failure-${index}`);
      expect(markup).not.toContain(`traceback-${index}`);
    }
  });

  it("hides nested tracebacks in run event details", () => {
    const markup = renderToStaticMarkup(
      <RunNodeActivityDetails
        runNode={runNode({})}
        runEvents={{
          events: [{
            id: "event", run_id: "run-id", project_id: "project-id",
            node_key: "transform", kind: "node.failed",
            payload: { message: "Step failed", details: { traceback: '/app/backend/private.py', count: 4 } },
            emitted_at: "2026-08-15T00:00:00Z",
          }],
          error: null,
          hasEarlier: false,
          loadingEarlier: false,
          loadEarlier: () => {},
        }}
      />,
    );
    expect(markup).toContain("Step failed");
    expect(markup).toContain("count");
    expect(markup).not.toContain("private.py");
  });

  it("hides internal paths embedded in failure messages", () => {
    const node = runNode({
      error_samples: [{ message: 'Traceback (most recent call last):\n  File "/app/backend/private.py", line 42' }],
    });
    const markup = renderToStaticMarkup(<RunNodeFailureDetails runNode={node} />);
    expect(markup).not.toContain("private.py");
    expect(markup).toContain("Something went wrong");
  });

  it("renders ICU-hostile diagnostic text without crashing", () => {
    // Regression: SQLAlchemy worker errors carry ``[parameters: {'key':
    // ...}]``; passing that through the translator threw
    // SyntaxError: MALFORMED_ARGUMENT and blew the workspace ErrorBoundary.
    const message =
      "unexpected node execution error: OperationalError: (psycopg2.OperationalError) SSL connection has been closed unexpectedly\n[parameters: {'project_branch_id': UUID('aaaaaaaa-0000-4000-8000-000000000005')}]";
    const node = runNode({
      error_samples: [{ message, kind: "OperationalError" }],
    });

    const markup = renderToStaticMarkup(
      <RunNodeFailureDetails runNode={node} />,
    );

    // The raw driver text and its parameters are never shown.
    expect(markup).toContain("Something went wrong. Please try again.");
    expect(markup).not.toContain("[parameters: {");
    expect(markup).not.toContain("psycopg2");
  });

  it("renders every transform warning with input and output counts", () => {
    const node = runNode({
      status: "succeeded",
      counts: {
        row_count: 0,
        input_row_count: 109,
        warnings: [
          { message: "first transform warning" },
          { message: "second transform warning" },
        ],
      },
    });

    const markup = renderToStaticMarkup(<RunSummary runNode={node} />);

    expect(markup).toContain("0");
    expect(markup).toContain("109");
    expect(markup).toContain("first transform warning");
    expect(markup).toContain("second transform warning");
  });

  it("explains failure details withheld for unverified inputs", () => {
    const node = runNode({ content_withheld_reason: "inputs_not_verified" });

    const markup = renderToStaticMarkup(
      <RunNodeFailureDetails runNode={node} />,
    );

    expect(markup).toContain(
      "error details are withheld because its inputs were not verified",
    );
    expect(markup).not.toContain("Failure samples");
  });

  it("explains a step hidden while its run's access is recalculated", () => {
    const node = runNode({ content_withheld_reason: "access_refreshing" });

    const markup = renderToStaticMarkup(
      <RunNodeFailureDetails runNode={node} />,
    );

    expect(markup).toContain(
      "hidden while access to the pipeline&#x27;s tables is recalculated",
    );
    expect(markup).not.toContain("Run the pipeline again");
  });
});
