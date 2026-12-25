// @vitest-environment jsdom
import { act, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { click, mount, query } from "@/components/ui/__tests__/mount";
import { listIdentityNamespaces } from "./api";
import { IdentifierClaimsEditor } from "./IdentifierClaimsEditor";
import type { IdentifierClaimDraft } from "./mappingDraftIdentity";

vi.mock("./api", () => ({ listIdentityNamespaces: vi.fn() }));

const NAMESPACES = [
  {
    name: "court_metrics_team_id",
    display_name: "Court Metrics team ID",
    tenant_id: null,
  },
  { name: "ncaa_team_code", display_name: "NCAA team code", tenant_id: null },
];

let latest: IdentifierClaimDraft[] = [];

function Harness({ initial }: { initial: IdentifierClaimDraft[] }) {
  const [claims, setClaims] = useState(initial);
  latest = claims;
  return (
    <IdentifierClaimsEditor
      claims={claims}
      columns={["teamid", "conference"]}
      resolutionDisabled={false}
      disabled={false}
      onChange={setClaims}
    />
  );
}

async function settle() {
  await act(async () => {
    await Promise.resolve();
  });
}

async function choose(select: HTMLSelectElement, value: string) {
  await act(async () => {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

function rows(host: HTMLElement) {
  return Array.from(
    host.querySelectorAll<HTMLElement>('[data-testid="identifier-claim-row"]'),
  );
}

function buttonNamed(host: HTMLElement, name: string) {
  const button = Array.from(host.querySelectorAll("button")).find(
    (candidate) =>
      candidate.textContent?.includes(name) ||
      candidate.getAttribute("aria-label") === name,
  );
  if (!button) throw new Error(`No button named ${name}`);
  return button;
}

afterEach(() => {
  vi.mocked(listIdentityNamespaces).mockReset();
  latest = [];
});

describe("identifier claims editor", () => {
  it("adds, edits, and removes a claim", async () => {
    vi.mocked(listIdentityNamespaces).mockResolvedValue(NAMESPACES);
    const { host } = await mount(<Harness initial={[]} />);
    await settle();

    await click(buttonNamed(host, "Add ID"));
    expect(rows(host)).toHaveLength(1);
    expect(latest[0]).toMatchObject({
      column: "teamid",
      role: "entity_unique",
    });
    expect(host.textContent).toContain("ID 1 needs an ID type.");

    const row = rows(host)[0];
    await choose(
      query<HTMLSelectElement>(row, 'select[aria-label="ID type"]'),
      "court_metrics_team_id",
    );
    await choose(
      query<HTMLSelectElement>(row, 'select[aria-label="ID column"]'),
      "conference",
    );
    await choose(
      query<HTMLSelectElement>(
        row,
        'select[aria-label="How Lodge uses this ID"]',
      ),
      "weak_signal",
    );
    expect(latest).toEqual([
      {
        namespace: "court_metrics_team_id",
        column: "conference",
        role: "weak_signal",
        confidence: null,
        conflict_scope: null,
        use_as_composite_component: null,
      },
    ]);
    expect(host.querySelector('[role="alert"]')).toBeNull();

    await click(buttonNamed(host, "Remove ID"));
    expect(rows(host)).toHaveLength(0);
    expect(latest).toEqual([]);
  });

  it("keeps a stored ID type and column selectable and flags the column", async () => {
    vi.mocked(listIdentityNamespaces).mockResolvedValue(NAMESPACES);
    const stored: IdentifierClaimDraft = {
      namespace: "legacy_team_key",
      column: "old_teamid",
      role: null,
      confidence: 0.9,
      conflict_scope: "source_asset",
      use_as_composite_component: false,
    };
    const { host } = await mount(<Harness initial={[stored]} />);
    await settle();

    const row = rows(host)[0];
    expect(
      query<HTMLSelectElement>(row, 'select[aria-label="ID type"]').value,
    ).toBe("legacy_team_key");
    expect(
      query<HTMLSelectElement>(row, 'select[aria-label="ID column"]').value,
    ).toBe("old_teamid");
    expect(
      query<HTMLSelectElement>(
        row,
        'select[aria-label="How Lodge uses this ID"]',
      ).value,
    ).toBe("composite_component");
    expect(row.textContent).toContain(
      "ID 1 reads old_teamid. Pick it as an identity column or map it as a property first.",
    );
    const [scope, composite] = Array.from(
      row.querySelectorAll<HTMLInputElement>('input[type="checkbox"]'),
    );
    expect(scope.checked).toBe(true);
    expect(composite.checked).toBe(false);
    await click(scope);
    expect(latest[0].conflict_scope).toBeNull();
    expect(latest[0].confidence).toBe(0.9);
  });

  it("falls back to typing the ID type when the list cannot load", async () => {
    vi.mocked(listIdentityNamespaces).mockRejectedValue(new Error("forbidden"));
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const { host } = await mount(
      <Harness initial={[{ ...emptyClaim(), column: "teamid" }]} />,
    );
    await settle();

    expect(host.textContent).toContain("Could not load the list of ID types.");
    const input = query<HTMLInputElement>(host, 'input[aria-label="ID type"]');
    expect(input).toBeTruthy();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});

function emptyClaim(): IdentifierClaimDraft {
  return {
    namespace: "",
    column: "",
    role: "entity_unique",
    confidence: null,
    conflict_scope: null,
    use_as_composite_component: null,
  };
}
