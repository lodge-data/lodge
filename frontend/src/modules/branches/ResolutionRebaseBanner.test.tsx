// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ResolutionRebaseBanner } from "./ResolutionRebaseBanner";
import type { BranchResolutionRun } from "./api";

vi.mock("@/lib/i18n", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/i18n")>()),
  useI18n: () => ({
    t: (text: string, values?: Record<string, unknown>) =>
      text.replace(/\{(\w+)\}/g, (_, key: string) => String(values?.[key])),
  }),
}));

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root.render(null));
});

async function render({
  rebase,
  error,
  busy = false,
  readOnly = false,
  onRebase = vi.fn(),
}: {
  rebase?: BranchResolutionRun;
  error?: string;
  busy?: boolean;
  readOnly?: boolean;
  onRebase?: () => void;
}) {
  await act(async () =>
    root.render(
      <ResolutionRebaseBanner
        rebase={rebase}
        error={error}
        busy={busy}
        readOnly={readOnly}
        onRebase={onRebase}
      />,
    ),
  );
  return { onRebase, button: container.querySelector("button") };
}

const run = (status: string, error_text: string | null = null) => ({
  id: "rebase-run",
  status,
  error_text,
});

it("offers the rebase when the identity resolution check failed", async () => {
  const { onRebase, button } = await render({});
  expect(container.textContent).toContain(
    "Rebase the branch's resolution onto Main",
  );
  expect(button?.textContent).toBe("Rebase resolution");
  await act(async () => button?.click());
  expect(onRebase).toHaveBeenCalledTimes(1);
});

it("hides the action for a reader who cannot manage the branch", async () => {
  const { button } = await render({ readOnly: true });
  expect(button).toBeNull();
});

it("shows progress, then tells the operator to merge again", async () => {
  let rendered = await render({ rebase: run("running"), busy: true });
  expect(container.textContent).toContain(
    "Rebasing the branch's resolution onto Main",
  );
  expect(rendered.button).toBeNull();
  rendered = await render({ rebase: run("completed") });
  expect(container.textContent).toContain("Choose Check & merge again");
  expect(rendered.button).toBeNull();
});

it("shows why a rebase failed and offers a retry", async () => {
  const { button } = await render({
    rebase: run("failed", "Mount Morris was ruled distinct on Main"),
  });
  expect(container.textContent).toContain(
    "The rebase did not finish: Mount Morris was ruled distinct on Main",
  );
  expect(button?.textContent).toBe("Retry rebase");
});

it("disables the action while busy and shows a request error", async () => {
  const { button } = await render({ busy: true, error: "Forbidden" });
  expect(button?.disabled).toBe(true);
  expect(container.textContent).toContain("Forbidden");
});
