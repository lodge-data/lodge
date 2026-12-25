import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const controls = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  confirm: vi.fn(),
  state: [] as unknown[],
  index: 0,
}));
// No DOM in this repo: call the component as a function and drive the real
// handlers found in the returned element tree.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useState: (initial: unknown) => {
    const slot = controls.index++;
    return [
      slot < controls.state.length ? controls.state[slot] : initial,
      vi.fn(),
    ];
  },
  useCallback: (callback: unknown) => callback,
  useEffect: () => {},
}));
vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
    rich: (text: string) => text,
  }),
}));
vi.mock("@/api/client", () => ({
  apiFetch: controls.apiFetch,
  ApiRequestError: class extends Error {},
}));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => controls.confirm,
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { AdminApiKeys } from "./AdminApiKeys";
import { MERGE_SCOPE, OPERATOR_SCOPES, PUBLIC_SCOPES } from "./apiKeyScopePresets";

type Props = {
  children?: unknown;
  "aria-label"?: string;
  checked?: boolean;
  onChange?: (event: { target: { checked: boolean } }) => Promise<void>;
};

function elements(node: unknown): ReactElement<Props>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!node || typeof node !== "object" || !("props" in node)) return [];
  const element = node as ReactElement<Props>;
  return [element, ...elements(element.props.children)];
}

const ROW = {
  id: "key-1",
  name: "ci-agent",
  user_id: "user-1",
  key_prefix: "exk_abcd",
  created_by: "user-1",
  created_at: "2026-09-27T00:00:00Z",
  last_used_at: null,
  revoked_at: null,
  project_ids: ["project-1"],
  expires_at: null,
};

function mergeToggle(scopes: string[]) {
  controls.index = 0;
  controls.state = [[{ ...ROW, scopes }]];
  const toggle = elements(AdminApiKeys()).find(
    (item) =>
      item.props["aria-label"] ===
      'Allow "ci-agent" to merge branches into Main',
  );
  if (!toggle) throw new Error("Missing merge toggle");
  return toggle;
}

describe("AdminApiKeys merge grant", () => {
  beforeEach(() => {
    controls.apiFetch.mockReset().mockResolvedValue([]);
    controls.confirm.mockReset();
  });

  it("grants merge:branches only after the operator confirms", async () => {
    const toggle = mergeToggle(["write:branches"]);
    expect(toggle.props.checked).toBe(false);

    controls.confirm.mockResolvedValue(false);
    await toggle.props.onChange?.({ target: { checked: true } });
    expect(controls.apiFetch).not.toHaveBeenCalledWith(
      "/api-keys/key-1/scopes",
      expect.anything(),
    );

    controls.confirm.mockResolvedValue(true);
    await toggle.props.onChange?.({ target: { checked: true } });
    expect(controls.apiFetch).toHaveBeenCalledWith("/api-keys/key-1/scopes", {
      method: "PATCH",
      body: JSON.stringify({ scopes: ["write:branches", "merge:branches"] }),
    });
  });

  it("removes the grant without a confirmation", async () => {
    const toggle = mergeToggle(["merge:branches", "write:branches"]);
    expect(toggle.props.checked).toBe(true);

    await toggle.props.onChange?.({ target: { checked: false } });
    expect(controls.confirm).not.toHaveBeenCalled();
    expect(controls.apiFetch).toHaveBeenCalledWith("/api-keys/key-1/scopes", {
      method: "PATCH",
      body: JSON.stringify({ scopes: ["write:branches"] }),
    });
  });
});

describe("Agent operator preset", () => {
  it("lets an agent create projects but never merge into Main", () => {
    expect(OPERATOR_SCOPES).toContain("write:projects");
    expect(OPERATOR_SCOPES).toContain("write:apps");
    expect(OPERATOR_SCOPES).toContain("read:models");
    expect(OPERATOR_SCOPES).toContain("write:models");
    expect(OPERATOR_SCOPES).not.toContain(MERGE_SCOPE);
    for (const scope of ["manage:external-apps", "manage:app-domains"]) {
      expect(PUBLIC_SCOPES.has(scope)).toBe(true);
      expect(OPERATOR_SCOPES).not.toContain(scope);
    }
  });
});
