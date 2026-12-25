import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import { AvatarPropertyEditor } from "./AvatarPropertyEditor";
import { avatarPropertyIsValid, draftFromType, entityWritePayload } from "./schemaEntityDraft";
import { updateEntityType, type EntityTypeDetail } from "./schemaApi";

afterEach(() => setApiFetchTransport(null));

const kind: EntityTypeDetail = {
  id: "kind", name: "company", display_name: "Company", description: null,
  icon: null, color: null, stratum: "world", parent_type: null,
  properties: [
    { name: "logo_url", type: "url" },
    { name: "image", type: "string" },
    { name: "employees", type: "number" },
  ],
  operational_config: null, geo_binding: {}, geo_track_binding: {},
  time_binding: {}, type_aliases: [], avatar_property: "logo_url",
  deprecated_at: null, created_at: "", updated_at: "",
};

it("offers declared text and URL details, keeping the saved selection", () => {
  const draft = draftFromType(kind);
  expect(draft.avatarProperty).toBe("logo_url");
  const html = renderToStaticMarkup(
    <AvatarPropertyEditor properties={draft.properties} value={draft.avatarProperty} onChange={vi.fn()} />,
  );
  expect(html).toContain("logo_url");
  expect(html).toContain("image");
  expect(html).not.toContain("employees");
  expect(avatarPropertyIsValid("logo_url", draft.properties)).toBe(true);
  expect(avatarPropertyIsValid("", draft.properties)).toBe(true);
  expect(avatarPropertyIsValid("employees", draft.properties)).toBe(false);
  expect(avatarPropertyIsValid("removed", draft.properties)).toBe(false);
});

it("saves and explicitly clears the picture binding", async () => {
  const bodies: Record<string, unknown>[] = [];
  setApiFetchTransport(async (_path, init) => {
    bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
    return Response.json(kind);
  });
  const draft = draftFromType(kind);
  await updateEntityType("project", kind.id, { ...entityWritePayload(draft), avatar_property: draft.avatarProperty });
  await updateEntityType("project", kind.id, { ...entityWritePayload(draft), avatar_property: null });
  expect(bodies[0].avatar_property).toBe("logo_url");
  expect(bodies[1].avatar_property).toBeUndefined();
  expect(bodies[1].clear_fields).toContain("avatar_property");
});
