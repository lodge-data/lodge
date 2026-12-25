// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";

import type { AccessRead, AccessUpdate } from "./publicAppAccess";
import { PublicAppAccessWalkthrough } from "./PublicAppAccessWalkthrough";

let root: Root;
let node: HTMLDivElement;

async function mount(
  kind: "hosted" | "external",
  initial: AccessRead | null,
  onSubmit: (access: AccessUpdate) => Promise<void> = vi.fn().mockResolvedValue(undefined),
) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () =>
    root.render(
      <PublicAppAccessWalkthrough
        open
        onOpenChange={() => {}}
        title="Publish"
        kind={kind}
        initial={initial}
        testPath="/api/app-workspaces/app/publication/access/test"
        submitLabel="Publish now"
        onSubmit={onSubmit}
      />,
    ),
  );
}

afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove();
  vi.unstubAllGlobals();
});

const checkedChoice = () =>
  document
    .querySelector<HTMLInputElement>('input[name="public-app-access-mode"]:checked')
    ?.closest("label")?.textContent ?? null;

const button = (label: string) =>
  [...document.querySelectorAll<HTMLButtonElement>("button")].find((candidate) =>
    candidate.textContent?.includes(label),
  );

it("preselects people in the organization for a hosted app with no saved policy", async () => {
  const onSubmit = vi.fn().mockResolvedValue(undefined);
  await mount("hosted", null, onSubmit);

  expect(checkedChoice()).toContain("People in your organization, signed in to Lodge");

  await act(async () => button("Continue")?.click());
  await act(async () => button("Publish now")?.click());
  expect(onSubmit).toHaveBeenCalledWith({ mode: "organization" });
});

it("keeps a hosted app's saved anyone-with-the-link choice", async () => {
  await mount("hosted", { mode: "link", sign_in: null });

  expect(checkedChoice()).toContain("No sign-in. Anyone holding the link can open the app.");
});

it("preselects the app's own signed-in users for an external app with no saved policy", async () => {
  await mount("external", null);

  expect(checkedChoice()).toContain("Signed-in users of your app");
});
