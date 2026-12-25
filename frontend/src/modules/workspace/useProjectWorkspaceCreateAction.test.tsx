// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { PROJECT_WORKSPACE_CREATE_SPECS } from "./projectWorkspaceCreateActions";
import { useProjectWorkspaceCreateAction } from "./useProjectWorkspaceCreateAction";

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

it("opens the app template installer from the App from template entry", async () => {
  const setters = {
    setNameTarget: vi.fn(),
    setOpenDialog: vi.fn(),
    setPickTarget: vi.fn(),
  };
  let create: ReturnType<typeof useProjectWorkspaceCreateAction> | null = null;
  function Probe() {
    create = useProjectWorkspaceCreateAction({ projectId: "p1", ...setters });
    return null;
  }
  await act(async () =>
    root.render(
      <MemoryRouter>
        <Probe />
      </MemoryRouter>,
    ),
  );
  const spec = PROJECT_WORKSPACE_CREATE_SPECS.find(
    (item) => item.id === "app_template",
  )!;
  expect(spec.label).toMatchObject({ defaultMessage: "App from template" });
  act(() => create!(spec));
  expect(setters.setOpenDialog).toHaveBeenCalledWith("install-app-template");
  expect(setters.setNameTarget).not.toHaveBeenCalled();
  expect(setters.setPickTarget).not.toHaveBeenCalled();
});
