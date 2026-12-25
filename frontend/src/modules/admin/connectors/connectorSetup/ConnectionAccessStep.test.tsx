// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { ConnectorTypeSpec } from "@/api/types";
import { ConnectionAccessStep } from "./ConnectionAccessStep";
import type { ConnectionAccess } from "./types";

const projects = [
  { id: "here", name: "Internal Operations" },
  { id: "elsewhere", name: "AcmeStats" },
];

const slack = {
  connector_type: "slack",
  display_name: "Slack",
  credentials_schema: {},
  write_record_types: [],
} as unknown as ConnectorTypeSpec;

function render(value: Partial<ConnectionAccess>, supportedActions = ["read"]) {
  const container = document.createElement("div");
  container.innerHTML = renderToStaticMarkup(
    <ConnectionAccessStep
      value={{
        audience: "projects",
        project_ids: [],
        allowed_actions: ["read"],
        background_enabled: false,
        ...value,
      }}
      onChange={vi.fn()}
      projects={projects}
      projectId="here"
      canShareTenant={false}
      spec={slack}
      supportedActions={supportedActions}
    />,
  );
  return container;
}

function sharedWith(container: HTMLElement) {
  return [...container.querySelectorAll("li")]
    .map((row) => row.textContent ?? "")
    .filter((text) => projects.some((project) => text.includes(project.name)));
}

function addable(container: HTMLElement) {
  const select = container.querySelector<HTMLSelectElement>(
    'select[aria-label="Add a project"]',
  );
  return [...(select?.options ?? [])].map((option) => option.textContent).slice(1);
}

describe("ConnectionAccessStep", () => {
  it("lets the owner add this project to an account shared only elsewhere", () => {
    const container = render({ project_ids: ["elsewhere"] });
    expect(sharedWith(container)).toEqual(["AcmeStats"]);
    expect(addable(container)).toEqual(["Internal Operations"]);
  });

  it("keeps this project on the list once it has access", () => {
    const container = render({ project_ids: ["here", "elsewhere"] });
    const here = [...container.querySelectorAll("li")].find((row) =>
      row.textContent?.includes("Internal Operations"),
    )!;
    expect(here.textContent).toContain("This project");
    expect(here.querySelector("button")).toBeNull();
    expect(addable(container)).toEqual([]);
  });

  it("shows clickable audience radio cards and explains personal vs shared access", () => {
    const container = render({ audience: "personal", project_ids: [] });
    const radios = [...container.querySelectorAll<HTMLButtonElement>('[role="radio"]')];
    expect(radios).toHaveLength(3);
    expect(radios[0].getAttribute("aria-checked")).toBe("true");
    expect(radios[0].textContent).toContain("Only me");
    expect(radios[1].getAttribute("aria-checked")).toBe("false");
    expect(radios[1].textContent).toContain("Specific projects");
    expect(radios[1].disabled).toBe(false);
    expect(radios[2].disabled).toBe(true);
    expect(radios[2].textContent).toContain("Only organization admins can share with everyone.");
    expect(container.textContent).toContain(
      "Nobody else can use your login, in any project.",
    );
    expect(container.textContent).not.toContain("Projects with access");
    // Unattended runs need a shared connection.
    const unattended = [...container.querySelectorAll("label")].find((label) =>
      label.textContent?.includes("Let pipelines use it unattended"),
    )!;
    expect(unattended.textContent).toContain("choose Specific projects instead of Only me");
    expect(unattended.querySelector("input")!.disabled).toBe(true);
  });

  it("lists each change it can make, off until allowed, and says when it reads only", () => {
    const writing = render({}, ["read", "slack.Message.create"]);
    const change = [...writing.querySelectorAll("label")].find((label) =>
      label.textContent?.includes("Post a message in a Slack channel"),
    )!;
    expect(change.querySelector("input")!.checked).toBe(false);
    expect(render({}).textContent).toContain("Lodge never changes anything in Slack.");
  });
});
