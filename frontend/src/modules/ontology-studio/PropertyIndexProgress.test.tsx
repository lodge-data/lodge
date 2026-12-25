import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PropertyIndexProgress } from "./PropertyIndexProgress";

const render = (run: Parameters<typeof PropertyIndexProgress>[0]["run"]) =>
  renderToStaticMarkup(<PropertyIndexProgress run={run} />);

describe("search update progress", () => {
  it("shows live statement work before the first page commits, excluding staging and reads", () => {
    const html = render({
      status: "running",
      stage: "index_typed_property_values",
      rows_processed: 0,
      rows_total: 31223,
      telemetry: {
        property_operations: {
          upsert: { calls: 14, failed_calls: 0, statement_rows: 776827 },
          stage_copy: { calls: 15, statement_rows: 832440 },
          read_existing: { calls: 15, statement_rows: 999999 },
        },
      },
    });
    expect(html).toContain("776,827");
    expect(html).not.toContain("832,440");
    expect(html).not.toContain("999,999");
    expect(html).toContain("Value changes committed</div><div");
    expect(html).toContain("Updating search");
    expect(html).toContain("Entities checked");
    expect(html).toContain("31,223");
  });
  it("keeps retry work distinct from committed changes and includes deletes", () => {
    const html = render({
      status: "failed",
      rows_processed: 10000,
      rows_total: 31223,
      telemetry: {
        property_operations: {
          upsert: {
            calls: 22,
            failed_calls: 2,
            statement_rows: 1500,
            committed_rows: 1000,
          },
          delete: {
            calls: 1,
            failed_calls: 0,
            statement_rows: 10,
            committed_rows: 10,
          },
        },
      },
    });
    for (const value of [
      "1,510",
      "1,010",
      "Failed",
      "Totals include retries",
      "rolled back",
    ])
      expect(html).toContain(value);
    expect(html).not.toContain("pending");
    expect(html).not.toContain("500");
  });
  it("retains unavailable measurements for old or invalid telemetry", () => {
    expect(render(null)).toBe("");
    const legacy = render({ status: "queued" });
    expect(legacy).toContain("Queued");
    expect(legacy).toContain("—");
    const invalid = render({
      status: "cancelled",
      rows_processed: -1,
      rows_total: NaN,
      telemetry: {
        property_operations: { upsert: { statement_rows: Infinity } },
      },
    });
    expect(invalid).toContain("Cancelled");
    expect(invalid).not.toContain("Infinity");
    expect(invalid).not.toContain("NaN");
  });
  it("renders settled insert categories and completed status", () => {
    const html = render({
      status: "completed",
      rows_processed: 2,
      rows_total: 2,
      telemetry: {
        property_operations: {
          insert_text: { statement_rows: 3, committed_rows: 3 },
          insert_number: { statement_rows: 4, committed_rows: 4 },
          insert_parsed: { statement_rows: 5, committed_rows: 5 },
        },
      },
    });
    expect(html).toContain("Completed");
    expect(html.match(/>12</g)).toHaveLength(2);
  });
});
