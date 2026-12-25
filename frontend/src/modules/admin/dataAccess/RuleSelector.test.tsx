// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { RuleSelector } from "./RuleSelector";
import type { Definition, Options } from "./api";

const options: Options = {
  users: [],
  groups: [],
  roles: [{ id: "role", name: "Reviewer" }],
  guests: [],
  service_accounts: [],
  identity_namespaces: [],
  asset_kinds: [],
  capabilities: [{ id: "ontology.data.read", name: "Read project records" }],
};

async function editor(initial: Definition) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const changed = vi.fn();
  function Editor() {
    const [rule, setRule] = useState(initial);
    return (
      <RuleSelector
        rule={rule}
        options={options}
        context={{ projectId: "project", tenantId: "tenant" }}
        targetEditable
        onChange={(next) => {
          changed(next);
          setRule(next);
        }}
      />
    );
  }
  await act(async () => root.render(<Editor />));
  return {
    changed,
    select: async (label: string, value: string) => {
      const control = host.querySelector<HTMLSelectElement>(
        `select[aria-label="${label}"]`,
      )!;
      expect(control).not.toBeNull();
      await act(async () => {
        control.value = value;
        control.dispatchEvent(new Event("change", { bubbles: true }));
      });
    },
    host,
    close: async () => {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}

it("keeps a migrated project-role restriction and its permission condition visible while editing", async () => {
  const view = await editor({
    kind: "grant",
    selector: {
      source: "role",
      selector_id: "role",
      role_scope: "project",
      required_capability: "ontology.data.read",
    },
    scopes: [],
    clearances: [],
  });
  try {
    expect(
      view.host.querySelector<HTMLSelectElement>(
        '[aria-label="Role membership"]',
      )!.value,
    ).toBe("project");
    expect(
      view.host.querySelector<HTMLSelectElement>(
        '[aria-label="Required project permission"]',
      )!.value,
    ).toBe("ontology.data.read");
    await view.select("Role membership", "effective");
    expect(view.changed.mock.lastCall![0].selector).toMatchObject({
      role_scope: "effective",
      required_capability: "ontology.data.read",
    });
    await view.select("Required project permission", "");
    expect(view.changed.mock.lastCall![0].selector).toMatchObject({
      role_scope: "effective",
      required_capability: null,
    });
  } finally {
    await view.close();
  }
});

it("requires an explicit current permission for a permission-based grant", async () => {
  const view = await editor({
    kind: "grant",
    selector: { source: "capability" },
    scopes: [],
    clearances: [],
  });
  try {
    const control = view.host.querySelector<HTMLSelectElement>(
      '[aria-label="Required project permission"]',
    )!;
    expect(control.required).toBe(true);
    expect(control.checkValidity()).toBe(false);
    await view.select("Required project permission", "ontology.data.read");
    expect(control.checkValidity()).toBe(true);
    expect(view.changed.mock.lastCall![0].selector).toEqual({
      source: "capability",
      required_capability: "ontology.data.read",
    });
  } finally {
    await view.close();
  }
});

it("shows each project permission's key beside its description", async () => {
  const view = await editor({
    kind: "grant",
    selector: { source: "capability" },
    scopes: [],
    clearances: [],
  });
  try {
    const labels = Array.from(
      view.host.querySelectorAll<HTMLOptionElement>(
        'select[aria-label="Required project permission"] option',
      ),
    ).map((option) => option.textContent);
    expect(labels).toContain("ontology.data.read: Read project records");
  } finally {
    await view.close();
  }
});
