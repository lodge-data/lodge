// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ProjectBranchReviewCheck } from "./api";
import { BranchOverlapBanner } from "./BranchOverlapBanner";
import { parseOverlapExample } from "./branchOverlapFormat";
import {
  blockingOverlapChecks,
  buildReconcilePrompt,
  reconcilableChecks,
} from "./branchReconcilePrompt";
import { runConfirmation } from "./branchReviewText";

vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
  }),
}));

const t = (text: string, values?: Record<string, string | number>) =>
  values
    ? Object.entries(values).reduce(
        (acc, [k, v]) => acc.replaceAll(`{${k}}`, String(v)),
        text,
      )
    : text;

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root.render(null));
  container.remove();
});

describe("branch overlap review and reconcile handoff", () => {
  const checks: ProjectBranchReviewCheck[] = [
    {
      name: "foreign_link_targets",
      status: "passed",
      detail: "Every link into another project still has its target",
    },
    {
      name: "parallel_relationship_types",
      status: "failed",
      detail:
        "1 new relationship type(s) share endpoints with existing Main relationship types.",
      examples: [
        "note_with_contact (note -> person) overlaps Main: note_with_owner (cross-project)",
      ],
      count: 1,
      reconcilable: true,
    },
    {
      name: "branch_sample_entities",
      status: "passed",
      detail:
        "This authored branch also adds 2 manually created record(s) without source provenance.",
      examples: ["ZZ Test Contact (delete me)", "ZZ Test Org (delete me)"],
      count: 2,
      informational: true,
      reconcilable: true,
    },
  ];

  it("extracts reconcilable and blocking overlap checks accurately", () => {
    expect(reconcilableChecks(checks).map((c) => c.name)).toEqual([
      "parallel_relationship_types",
      "branch_sample_entities",
    ]);
    expect(blockingOverlapChecks(checks).map((c) => c.name)).toEqual([
      "parallel_relationship_types",
    ]);
  });

  it("renders examples and hands structured findings to Reconcile on branch", async () => {
    const onReconcile = vi.fn();
    await act(async () =>
      root.render(
        <BranchOverlapBanner
          branchName="Sandbox"
          findings={reconcilableChecks(checks)}
          busy={false}
          readOnly={false}
          onReconcile={onReconcile}
        />,
      ),
    );

    expect(container.textContent).toContain("Note with contact");
    expect(container.textContent).toContain("Note → Person");
    expect(container.textContent).toContain("Note with owner");
    expect(container.textContent).toContain("shared");
    expect(container.textContent).toContain("ZZ Test Contact (delete me)");
    expect(container.querySelector("details")?.hasAttribute("open")).toBe(
      false,
    );

    const button = container.querySelector("button");
    expect(button?.textContent).toBe("Reconcile on branch");
    await act(async () => {
      button?.click();
    });

    expect(onReconcile).toHaveBeenCalledTimes(1);
    const prompt = onReconcile.mock.calls[0][0] as string;
    expect(prompt).toContain('Reconcile the "Sandbox" branch with Main');
    expect(prompt).toContain("note_with_contact (note -> person) overlaps Main");
    expect(prompt).toContain("ZZ Test Contact (delete me)");
    expect(prompt).toContain("ontologyOf(...)");
  });

  it("warns in merge confirmation when blocking overlaps exist", () => {
    const prompt = runConfirmation(t, "merge", 0, 2);
    expect(prompt.title).toBe("Merge with overlapping types");
    expect(prompt.confirmLabel).toBe("Merge anyway");
    expect(prompt.variant).toBe("destructive");
    expect(prompt.description).toContain("2");
  });

  it("builds a clean prompt directly via buildReconcilePrompt", () => {
    const text = buildReconcilePrompt("Feature", reconcilableChecks(checks));
    expect(text).toContain("Keep genuinely net-new capabilities");
  });

  it("parses relationship, operation, and plain overlap strings cleanly", () => {
    expect(
      parseOverlapExample(
        "athlete_contact (person -> person) overlaps Main: coached_by, same_acmestats_person (cross-project)",
      ),
    ).toEqual({
      kind: "relationship",
      name: "Athlete contact",
      rawName: "athlete_contact",
      from: "Person",
      to: "Person",
      existing: [
        { label: "Coached by", raw: "coached_by", crossProject: false },
        {
          label: "Same acmestats person",
          raw: "same_acmestats_person",
          crossProject: true,
        },
      ],
    });
    expect(
      parseOverlapExample(
        "create_request (on athlete_record) overlaps Main: log_issue",
      ),
    ).toEqual({
      kind: "operation",
      name: "Create request",
      rawName: "create_request",
      target: "Athlete record",
      existing: [{ label: "Log issue", raw: "log_issue", crossProject: false }],
    });
    expect(parseOverlapExample("ZZ Test Coach (delete me)")).toEqual({
      kind: "item",
      label: "ZZ Test Coach (delete me)",
    });
  });
});
