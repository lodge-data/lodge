import { describe, expect, it } from "vitest";

import {
  activityFailed,
  activityIssueText,
  activityDisplayName,
  activityRowCategory,
  activityRowDetail,
  extractActivityCodeBlock,
  extractActivityPreview,
  humanizeToolName,
  parseShellActivityTitle,
  summarizeActivityRollup,
} from "./AgentActivityModel";

describe("typed tool labels", () => {
  it("names the typed read tools the agent calls beside the shell", () => {
    expect(humanizeToolName("get_project_overview")).toBe(
      "Checked project overview",
    );
    expect(humanizeToolName("search_project_assets")).toBe("Searched project");
    expect(humanizeToolName("traverse_ontology")).toBe("Followed relationships");
    expect(humanizeToolName("query_project_sql")).toBe("Queried project data");
    expect(humanizeToolName("tool_search")).toBe("Found tools");
  });
});

describe("shell activity", () => {
  it("renders the complete shell command as Bash", () => {
    expect(
      extractActivityCodeBlock("execute_shell", {
        command: "lodge tools ontology | head -20",
      }),
    ).toEqual({ code: "lodge tools ontology | head -20", language: "bash" });
    expect(humanizeToolName("execute_shell")).toBe("Ran shell command");
  });

  it("derives Lodge capability actions from the command that actually ran", () => {
    expect(
      activityDisplayName(
        "execute_shell",
        {
          command:
            "lodge call control_workflow_automation --json '{\"action\":\"get_run\",\"run_id\":\"run-1\"}'",
        },
        humanizeToolName,
      ),
    ).toBe("Inspect pipeline run");
    expect(
      activityDisplayName(
        "execute_shell",
        { command: "pwd" },
        humanizeToolName,
      ),
    ).toBe("Inspect workspace files");
  });

  it("parses the recurring command shapes from the production transcript", () => {
    expect(
      parseShellActivityTitle(
        "lodge call query_project_sql --json '{\"action\":\"catalog\",\"scope\":\"tables\"}'",
      ),
    ).toBe("Inspect project data catalog");
    expect(
      parseShellActivityTitle(
        "lodge call control_ontology_workspace --json '{\"action\":\"list_table_mappings\"}'",
      ),
    ).toBe("List table mappings");
    expect(
      parseShellActivityTitle(
        "python - <<'PY'\nimport subprocess\nsubprocess.run(['lodge','call','query_workflow_automation'])\nPY",
      ),
    ).toBe("Inspect pipelines");
    expect(
      parseShellActivityTitle(
        "python - <<'PY'\nargs={'action':'generate_workflow'}\nsubprocess.run(['lodge','call','control_workflow_automation','--json'])\nPY",
      ),
    ).toBe("Create workflow");
    expect(
      parseShellActivityTitle("lodge help control_ontology_workspace"),
    ).toBe("Inspect ontology workspace instructions");
    expect(parseShellActivityTitle("lodge tools")).toBe(
      "List Lodge capabilities",
    );
    expect(
      parseShellActivityTitle(
        "python - <<'PY'\nimport json\nprint(json.load(open('.lodge/results/result.json')))\nPY",
      ),
    ).toBe("Inspect saved Lodge result");
    expect(parseShellActivityTitle("rg -n 'action' .lodge")).toBe(
      "Search workspace files",
    );
  });
});

describe("extractActivityPreview", () => {
  it("retains full text output instead of storing a capped preview", () => {
    const fullText = "a".repeat(4_500);

    const preview = extractActivityPreview({ materialized_text: fullText });

    expect(preview).toEqual({ kind: "text", text: fullText, truncated: false });
  });

  it("preserves upstream truncation disclosure when the source marks it", () => {
    const preview = extractActivityPreview({
      preview_text: "shortened upstream",
      preview_truncated: true,
    });

    expect(preview).toEqual({
      kind: "text",
      text: "shortened upstream",
      truncated: true,
    });
  });

  it("renders a named record collection instead of collapsing it to count", () => {
    const preview = extractActivityPreview({
      contracts: [
        { entity_type: "person", strategy: "deterministic" },
        { entity_type: "organization", strategy: "probabilistic" },
        { entity_type: "place", strategy: "deterministic" },
      ],
      count: 3,
      options: { strategies: ["deterministic", "probabilistic"] },
    });

    expect(preview).toEqual({
      kind: "table",
      label: "Contracts",
      rowCount: 3,
      columns: ["entity_type", "strategy"],
      rows: [
        { entity_type: "person", strategy: "deterministic" },
        { entity_type: "organization", strategy: "probabilistic" },
        { entity_type: "place", strategy: "deterministic" },
      ],
    });
  });

  it("keeps the full table count when the inline row preview is bounded", () => {
    const rows = Array.from({ length: 12 }, (_, index) => ({
      name: `Row ${index + 1}`,
    }));

    const preview = extractActivityPreview({ rows });

    expect(preview).toMatchObject({
      kind: "table",
      label: null,
      rowCount: 12,
    });
    expect(preview?.kind === "table" ? preview.rows : []).toHaveLength(5);
  });

  it("keeps an empty table result visible when only its count is available", () => {
    expect(extractActivityPreview({ row_count: 204, rows: [] })).toEqual({
      kind: "table",
      label: null,
      rowCount: 204,
      columns: [],
      rows: [],
    });
  });

  it("labels an empty named collection instead of showing a bare count", () => {
    expect(extractActivityPreview({ contracts: [], count: 0 })).toEqual({
      kind: "table",
      label: "Contracts",
      rowCount: 0,
      columns: [],
      rows: [],
    });
  });
});

describe("activityIssueText", () => {
  it("treats a failed shell payload as failed without an outer error flag", () => {
    expect(
      activityFailed({
        isError: false,
        result: { ok: false, returncode: 1, stderr_preview: "delivery failed" },
      }),
    ).toBe(true);
  });

  it("treats a nonzero return code as failed when ok is absent", () => {
    expect(
      activityFailed({ isError: false, result: { returncode: 13 } }),
    ).toBe(true);
  });

  it("does not claim a schema error is retrying", () => {
    expect(
      activityIssueText({
        isError: true,
        result: {
          error: "unsupported config keys",
          error_kind: "invalid_args",
          retryable: false,
        },
      }),
    ).toBe("Tool call failed: unsupported config keys");
  });

  it("labels only explicitly retryable failures as retrying", () => {
    expect(
      activityIssueText({
        isError: true,
        result: {
          error: "provider temporarily unavailable",
          error_kind: "infra",
          retryable: true,
        },
      }),
    ).toBe("Tool call failed, retrying: provider temporarily unavailable");
  });
});

describe("quiet activity rollup and row metadata", () => {
  it("summarizes multi-step activity groups into a natural sentence", () => {
    expect(
      summarizeActivityRollup(
        [
          { tool: "list_documents", isError: false },
          { tool: "get_project_overview", isError: false },
          {
            tool: "execute_shell",
            input: { command: "python -c 'print(1)'" },
            isError: false,
          },
          { tool: "control_app_workspace", isError: false },
        ],
        humanizeToolName,
      ),
    ).toBe("Updated 1 item, ran 1 command, and inspected 2 items");
  });

  it("extracts concise single-line row details and categories", () => {
    expect(
      activityRowCategory("execute_shell", { command: "rg -n foo src/" }),
    ).toBe("search");
    expect(
      activityRowDetail("execute_shell", { command: "# comment\nrg -n foo src/" }),
    ).toBe("rg -n foo src/");
    expect(
      activityRowDetail("control_app_workspace", {
        workspace_name: "Logistics Control",
      }),
    ).toBe("Logistics Control");
    expect(
      activityRowDetail("control_document_workspace", {
        action: "native_replace",
      }),
    ).toBe("native replace");
  });
});
