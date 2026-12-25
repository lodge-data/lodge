// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { setApiFetchTransport } from "@/api/client";
import { LinkEndpointField, type LinkSide } from "./LinkEndpointField";
import {
  EMPTY_RELATIONSHIP_DRAFT,
  linkSideText,
  relationshipCreatePayload,
  relationshipSidesReady,
  relationshipWritePayload,
} from "./relationshipDraft";

const ATHLETICS = "6f1c2f0e-0000-4000-8000-000000000001";
const names = new Map([[ATHLETICS, "Athletics"]]);

afterEach(() => setApiFetchTransport(null));

describe("link kind drafts", () => {
  it("sends each side's project on create and never on update", () => {
    const draft = {
      ...EMPTY_RELATIONSHIP_DRAFT,
      name: "plays_for",
      display_name: "Plays for",
      from_entity_type: "player",
      to_entity_type: "team",
      to_type_project_id: ATHLETICS,
    };
    expect(relationshipCreatePayload(draft)).toMatchObject({
      name: "plays_for",
      from_type_project_id: null,
      to_type_project_id: ATHLETICS,
      to_entity_type: "team",
    });
    expect(relationshipWritePayload(draft)).not.toHaveProperty(
      "to_type_project_id",
    );
  });

  it("requires one named kind on a side in another project", () => {
    const foreign = {
      ...EMPTY_RELATIONSHIP_DRAFT,
      to_type_project_id: ATHLETICS,
      to_entity_type: "",
    };
    expect(relationshipSidesReady(EMPTY_RELATIONSHIP_DRAFT)).toBe(true);
    expect(relationshipSidesReady(foreign)).toBe(false);
    expect(relationshipSidesReady({ ...foreign, to_entity_type: "*" })).toBe(
      false,
    );
    expect(relationshipSidesReady({ ...foreign, to_entity_type: "team" })).toBe(
      true,
    );
  });

  it("names the project of a cross-project side", () => {
    expect(linkSideText("team", null, names)).toBe("team");
    expect(linkSideText("team", ATHLETICS, names)).toBe("team in Athletics");
    expect(linkSideText("team", "unknown", names)).toBe(
      "team in another project",
    );
  });
});

async function renderField(
  side: LinkSide,
  onChange: (side: LinkSide) => void,
  projectLocked = false,
) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <LinkEndpointField
        label="To"
        side={side}
        homeTypeNames={["player"]}
        projects={[{ id: ATHLETICS, name: "Athletics" }]}
        projectNames={names}
        projectLocked={projectLocked}
        onChange={onChange}
      />,
    ),
  );
  return {
    host,
    cleanup: async () => {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}

describe("LinkEndpointField", () => {
  it("switches a side to another project and lists that project's kinds", async () => {
    const paths: string[] = [];
    setApiFetchTransport(async (path) => {
      paths.push(String(path));
      return Response.json([
        { name: "team", deprecated_at: null },
        { name: "retired_team", deprecated_at: "2026-01-01T00:00:00Z" },
      ]);
    });
    const onChange = vi.fn();
    const home = await renderField({ projectId: null, typeName: "*" }, onChange);
    const projectSelect = home.host.querySelector<HTMLSelectElement>(
      'select[aria-label="To project"]',
    )!;
    expect(
      [...projectSelect.options].map((option) => option.textContent),
    ).toEqual(["This project", "Athletics"]);
    await act(async () => {
      projectSelect.value = ATHLETICS;
      projectSelect.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(onChange).toHaveBeenCalledWith({ projectId: ATHLETICS, typeName: "" });
    await home.cleanup();

    const foreign = await renderField(
      { projectId: ATHLETICS, typeName: "" },
      onChange,
    );
    await act(async () => {});
    const kindSelect = foreign.host.querySelector<HTMLSelectElement>(
      'select[aria-label="To kind"]',
    )!;
    expect([...kindSelect.options].map((option) => option.value)).toEqual([
      "",
      "team",
    ]);
    expect(paths.some((path) => path.includes(`project_id=${ATHLETICS}`))).toBe(
      true,
    );
    await foreign.cleanup();
  });

  it("shows a saved side's project without letting it change", async () => {
    setApiFetchTransport(async () => Response.json([{ name: "team", deprecated_at: null }]));
    const field = await renderField(
      { projectId: ATHLETICS, typeName: "team" },
      vi.fn(),
      true,
    );
    expect(field.host.textContent).toContain("Project: Athletics");
    expect(field.host.querySelector('select[aria-label="To project"]')).toBeNull();
    await field.cleanup();
  });
});
