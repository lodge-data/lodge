import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { ModelRun } from "./api";
import { ModelEvaluationExamples } from "./ModelEvaluationExamples";
import { EvaluationValue } from "./EvaluationValue";
import { comparisonOutcome, evaluationValue } from "./evaluationTypes";

const preview = vi.hoisted(() => vi.fn());
vi.mock("@/modules/data-table-branches/useTableRowsPreview", () => ({
  useTableRowsPreview: preview,
}));

describe("evaluation examples", () => {
  it("reads the immutable transaction and exposes complete values behind row previews", () => {
    const full = "review evidence ".repeat(1000);
    preview.mockReturnValue({
      status: "ready",
      page: {
        rows: [{ case: "Example A", predicted: 0, actual: 1, note: full }],
      },
    });
    const run = {
      id: "run",
      status: "succeeded",
      result_summary: {
        evaluation: {
          schema_version: 1,
          table_id: "output",
          transaction_id: "frozen",
          row_count: 51,
          comparisons: [
            {
              label: "Count",
              prediction: "predicted",
              actual: "actual",
              kind: "value",
            },
          ],
          case_id_column: "case",
          context_columns: ["note"],
        },
      },
    } as unknown as ModelRun;
    const html = renderToStaticMarkup(
      <ModelEvaluationExamples projectId="project" run={run} />,
    );
    expect(preview).toHaveBeenCalledWith(
      expect.objectContaining({
        tableId: "output",
        asOfTransaction: "frozen",
        projectId: "project",
        offset: 0,
        limit: 50,
      }),
    );
    expect(html).toContain(full);
    expect(html).toContain("1–50 / 51");
    expect(html).toContain("Different");
    expect(html).toContain("Prediction minus answer");
  });

  it("distinguishes absent evidence and denied access", () => {
    const run = {
      id: "metrics",
      status: "succeeded",
      result_summary: { metrics: { accuracy: 1 } },
    } as unknown as ModelRun;
    expect(
      renderToStaticMarkup(
        <ModelEvaluationExamples projectId="project" run={run} />,
      ),
    ).toContain("recorded metrics only");
    preview.mockReturnValue({ status: "denied" });
    run.result_summary = {
      evaluation: {
        table_id: "private",
        transaction_id: "frozen",
        row_count: 1,
        comparisons: [
          {
            label: "Label",
            prediction: "predicted",
            actual: "actual",
            kind: "value",
          },
        ],
        context_columns: [],
        schema_version: 1,
      },
    };
    expect(
      renderToStaticMarkup(
        <ModelEvaluationExamples projectId="project" run={run} />,
      ),
    ).toContain("You do not have access");
  });

  it("compares categories, numbers, and structured answers without treating missing labels as correct", () => {
    expect(comparisonOutcome("1", 1)).toBe("different");
    expect(comparisonOutcome(false, false)).toBe("match");
    expect(comparisonOutcome(0, 0)).toBe("match");
    expect(comparisonOutcome(null, null)).toBe("missing");
    expect(comparisonOutcome({ a: 1, b: [2] }, { b: [2], a: 1 })).toBe("match");
    expect(comparisonOutcome("[1]", [1])).toBe("different");
    expect(comparisonOutcome([2, 1], [1, 2])).toBe("different");
    expect(evaluationValue("[literal text]")).toBe("[literal text]");
    const html = renderToStaticMarkup(
      <EvaluationValue value={{ category: "positive", events: [1, 2] }} />,
    );
    expect(html).toContain("positive");
    expect(html).toContain("events");
    expect(html).not.toContain("&quot;category&quot;");
  });
});
