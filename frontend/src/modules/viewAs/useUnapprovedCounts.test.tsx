// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { PERSONA_CHECK_CHANGED_EVENT } from "./unapprovedChanges";
import { useUnapprovedCounts } from "./useUnapprovedCounts";

const apiFetch = vi.fn();
vi.mock("@/api/client", () => ({
  apiFetch: (...args: unknown[]) => apiFetch(...args),
}));
let capabilities = new Set<string>();
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({ can: (capability: string) => capabilities.has(capability) }),
}));

let root: Root;
let container: HTMLDivElement;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  capabilities = new Set(["access.check", "access.rules.write"]);
  apiFetch.mockResolvedValue({
    projects: [
      { id: "a", name: "A", unapproved_changes: 2 },
      { id: "b", name: "B", unapproved_changes: 0 },
      { id: "c", name: "C", unapproved_changes: 3 },
    ],
  });
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.clearAllMocks();
});

function Count({ project }: { project?: string }) {
  const counts = useUnapprovedCounts(null);
  return (
    <span>{project ? (counts.byProject.get(project) ?? 0) : counts.total}</span>
  );
}

async function render(node: React.ReactNode) {
  await act(async () => root.render(node));
  await act(async () => {});
}

it("shares one read between every place that shows the count", async () => {
  await render(
    <>
      <Count />
      <Count project="c" />
      <Count project="b" />
    </>,
  );
  expect(container.textContent).toBe("530");
  expect(apiFetch).toHaveBeenCalledTimes(1);
});

it("reads again when the persona checks tab says the check changed", async () => {
  await render(<Count />);
  apiFetch.mockResolvedValue({
    projects: [{ id: "a", name: "A", unapproved_changes: 1 }],
  });
  await act(async () => {
    window.dispatchEvent(new Event(PERSONA_CHECK_CHANGED_EVENT));
  });
  await act(async () => {});
  expect(container.textContent).toBe("1");
  expect(apiFetch).toHaveBeenCalledTimes(2);
});

it("asks nothing for someone who cannot accept the changes", async () => {
  capabilities = new Set(["access.check"]);
  await render(<Count />);
  expect(container.textContent).toBe("0");
  expect(apiFetch).not.toHaveBeenCalled();
});
