// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { ValuesEditor } from "./ValuesEditor";
import type { Options, Values } from "./api";

const options: Options = {
  users: [],
  groups: [],
  roles: [],
  guests: [],
  service_accounts: [],
  identity_namespaces: [],
  asset_kinds: [],
  capabilities: [],
};

async function render(initial: Values) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const changed = vi.fn();
  function Editor() {
    const [value, setValue] = useState(initial);
    return (
      <ValuesEditor
        value={value}
        grant={false}
        options={options}
        onChange={(next) => {
          changed(next);
          setValue(next);
        }}
      />
    );
  }
  await act(async () => root.render(<Editor />));
  return { host, changed };
}

const alternatives: Values = {
  source: "alternatives",
  any_of: [
    {
      match: "any",
      all_of: [{ source: "constant", values: ["finance"] }],
    },
  ],
};

it("switches an alternative between every key and any one key", async () => {
  const { host, changed } = await render(alternatives);
  const select = host.querySelector<HTMLSelectElement>(
    'select[aria-label="Keys this alternative requires"]',
  );
  expect(select?.value).toBe("any");
  await act(async () => {
    select!.value = "all";
    select!.dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(changed).toHaveBeenLastCalledWith({
    ...alternatives,
    any_of: [{ ...alternatives.any_of![0], match: "all" }],
  });
});

it("keeps an alternative's match when its requirements are edited", async () => {
  const { host, changed } = await render(alternatives);
  const add = [...host.querySelectorAll("button")].find(
    (button) => button.textContent === "Add required key set",
  );
  await act(async () => add!.click());
  const next = changed.mock.lastCall![0] as Values;
  expect(next.any_of![0].match).toBe("any");
  expect(next.any_of![0].all_of).toHaveLength(2);
});
