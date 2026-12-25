// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { IconFile } from "@tabler/icons-react";
import { MemoryRouter } from "react-router-dom";
import { WorkspaceLauncher } from "./WorkspaceLauncher";

vi.mock("@/modules/library/createActivity", () => ({
  useLibraryCreateActivity: () => vi.fn(),
}));

const pipelines = Array.from({ length: 7 }, (_, index) => ({
  id: `p${index}`,
  label: `Pipeline ${index}`,
}));
const listPipelines = vi.fn(async () => pipelines);

vi.mock("@/modules/workspace/createKindRegistry", () => {
  const spec = {
    id: "workflow_automation",
    label: "Pipeline",
    pluralLabel: "Pipelines",
    newButtonLabel: "New pipeline",
    icon: IconFile,
    action: { mode: "blank-form" },
    picker: {
      workspaceType: "workflow_automation",
      list: () => listPipelines(),
      openData: (id: string) => ({ workspace_id: id }),
    },
  };
  return { CREATE_REGISTRY: [spec], getPickerSpecs: () => [spec] };
});

async function renderLauncher(props: {
  onOpen?: () => void;
  onOpenLibrary?: () => void;
}) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter>
        <WorkspaceLauncher
          projectId="project"
          onOpen={props.onOpen ?? vi.fn()}
          onOpenLibrary={props.onOpenLibrary}
        />
      </MemoryRouter>,
    ),
  );
  return { host, unmount: () => act(async () => root.unmount()) };
}

/** Loads the module again so earlier tests' cached rows do not apply. */
async function renderLauncherFresh() {
  vi.resetModules();
  const { WorkspaceLauncher: Fresh } = await import("./WorkspaceLauncher");
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter>
        <Fresh projectId="project" onOpen={vi.fn()} />
      </MemoryRouter>,
    ),
  );
  return { host, unmount: () => act(async () => root.unmount()) };
}

function buttonsWithText(host: HTMLElement, text: string) {
  return [...host.querySelectorAll("button")].filter((button) =>
    button.textContent?.includes(text),
  );
}

it("lists existing items without a click and expands long lists", async () => {
  const onOpen = vi.fn();
  const { host, unmount } = await renderLauncher({ onOpen });
  try {
    expect(buttonsWithText(host, "Pipeline ")).toHaveLength(5);
    const more = buttonsWithText(host, "+2 more")[0];
    await act(async () => more.click());
    expect(buttonsWithText(host, "Pipeline ")).toHaveLength(7);

    await act(async () => buttonsWithText(host, "Pipeline 6")[0].click());
    expect(onOpen).toHaveBeenCalledWith("workflow_automation", {
      workspace_id: "p6",
    });
  } finally {
    await unmount();
  }
});

it("filters every kind by the search box", async () => {
  const { host, unmount } = await renderLauncher({});
  try {
    const input = host.querySelector("input")!;
    const setValue = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setValue.call(input, "pipeline 3");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(
      buttonsWithText(host, "Pipeline ").map((b) => b.textContent),
    ).toEqual(["Pipeline 3"]);

    await act(async () => {
      setValue.call(input, "nothing like this");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(host.textContent).toContain("Nothing matches");
  } finally {
    await unmount();
  }
});

it("opens Library from the header", async () => {
  const openLibrary = vi.fn();
  const { host, unmount } = await renderLauncher({
    onOpenLibrary: openLibrary,
  });
  try {
    await act(async () => buttonsWithText(host, "Open Library")[0].click());
    expect(openLibrary).toHaveBeenCalledOnce();
  } finally {
    await unmount();
  }
});

it("shows a load failure with a retry that lists again", async () => {
  listPipelines.mockRejectedValueOnce(new Error("Server unavailable"));
  const { host, unmount } = await renderLauncherFresh();
  try {
    expect(host.querySelector('[role="alert"]')?.textContent).toBe(
      "Server unavailable",
    );
    await act(async () => buttonsWithText(host, "Try again")[0].click());
    expect(buttonsWithText(host, "Pipeline ")).toHaveLength(5);
  } finally {
    await unmount();
  }
});

it("opens the project Data Map from the picker", async () => {
  const onOpen = vi.fn();
  const { host, unmount } = await renderLauncher({ onOpen });
  try {
    await act(async () =>
      buttonsWithText(host, "Open the Data Map")[0].click(),
    );
    expect(onOpen).toHaveBeenCalledWith("ontology", {
      workspace_id: "project",
    });
  } finally {
    await unmount();
  }
});
