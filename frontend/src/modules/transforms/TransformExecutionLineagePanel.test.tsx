import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { TransformExecutionLineageResponse } from "./api";
import {
  TransformExecutionLineagePanel,
  TransformRunHistoryContent,
} from "./TransformExecutionLineagePanel";

const harness = vi.hoisted(() => ({
  lineageProps: [] as Array<Record<string, unknown>>,
}));

vi.mock("@/modules/lineage/AssetLineageSection", () => ({
  AssetLineageSection: (props: Record<string, unknown>) => {
    harness.lineageProps.push(props);
    return <div data-testid="asset-lineage-section" />;
  },
}));

vi.mock("@/lib/i18n", async (loadOriginal) => {
  const original = await loadOriginal<typeof import("@/lib/i18n")>();
  return {
    ...original,
    useI18n: () => ({
      t: (value: string) => value,
      rich: (value: string, values?: Record<string, unknown>) =>
        Object.entries(values ?? {}).reduce<string>(
          (text, [key, replacement]) =>
            typeof replacement === "function"
              ? text
              : text.replace(`{${key}}`, String(replacement)),
          value,
        ),
    }),
  };
});

function lineageResponse(): TransformExecutionLineageResponse {
  return {
    transform_id: "transform-1",
    transform_version: 3,
    inputs: [{ kind: "datatable", id: "input-1", name: "Raw games" }],
    output: { kind: "datatable", id: "output-1", name: "Game scores" },
    runs: [
      {
        id: "run-1",
        kind: "sql",
        outcome: "success",
        duration_ms: 1500,
        output_row_count: 42,
        output_bytes: null,
        runner_exit_code: null,
        emitted_at: "2026-09-30T12:00:00Z",
        created_by: null,
        version: {
          id: "version-3",
          version_number: 3,
          label: "reviewed",
          created_at: "2026-09-30T11:00:00Z",
        },
        materialization: null,
      },
    ],
  };
}

describe("TransformExecutionLineagePanel", () => {
  it("renders the shared asset lineage graph focused on the transform above the run history", () => {
    harness.lineageProps = [];
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <TransformExecutionLineagePanel
          projectId="project-1"
          transformId="transform-1"
          reloadKey={0}
        />
      </MemoryRouter>,
    );

    expect(harness.lineageProps).toEqual([
      {
        projectId: "project-1",
        assetKind: "transform",
        assetId: "transform-1",
      },
    ]);
    expect(html.indexOf('data-testid="asset-lineage-section"')).toBeLessThan(
      html.indexOf('data-testid="transform-execution-runs"'),
    );
    expect(html).toContain('data-testid="transform-execution-lineage-loading"');
    expect(html).not.toContain("Latest run checkpoint");
  });
});

describe("TransformRunHistoryContent", () => {
  it("lists recorded runs with their outcome and checkpoint", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <TransformRunHistoryContent
          projectId="project-1"
          state={{ status: "ready", data: lineageResponse() }}
        />
      </MemoryRouter>,
    );

    expect(html).toContain('data-testid="transform-lineage-run-run-1"');
    expect(html).toContain("success");
    expect(html).toContain("1.5s");
    expect(html).toContain("reviewed");
  });

  it("shows the empty state when the transform has never run", () => {
    const data = { ...lineageResponse(), runs: [] };
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <TransformRunHistoryContent
          projectId="project-1"
          state={{ status: "ready", data }}
        />
      </MemoryRouter>,
    );

    expect(html).toContain('data-testid="transform-execution-lineage-empty"');
    expect(html).toContain("No transform runs have been recorded.");
  });

  it("surfaces a load failure", () => {
    const html = renderToStaticMarkup(
      <TransformRunHistoryContent
        projectId="project-1"
        state={{ status: "error", message: "Transform not found" }}
      />,
    );

    expect(html).toContain('data-testid="transform-execution-lineage-error"');
    expect(html).toContain("Transform not found");
  });
});
