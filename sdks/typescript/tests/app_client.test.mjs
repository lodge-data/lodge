import assert from "node:assert/strict";
import test from "node:test";

import { createLodgeClient } from "../dist/app_client.js";

const APP_ID = `lapp_${"0".repeat(32)}`;

function recording(responses) {
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({ url: new URL(url), init });
    return responses.shift() ?? Response.json({});
  };
  return { calls, fetch };
}

test("reads go to the app's public routes with the user's token and no cookie", async () => {
  const { calls, fetch } = recording([Response.json({ items: [], total: 0 })]);
  const lodge = createLodgeClient({
    baseUrl: "https://lodge.test/",
    appId: APP_ID,
    getToken: async () => "user.jwt.token",
    fetch,
  });

  await lodge.ontology.listEntities({ entityType: "athlete", limit: 5 });

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url.pathname, `/api/public-apps/${APP_ID}/ontology/entities/page`);
  assert.equal(calls[0].url.searchParams.get("project_id"), null);
  assert.equal(calls[0].init.headers.Authorization, "Bearer user.jwt.token");
  assert.equal(calls[0].init.credentials, "omit");
});

test("a refused token is refreshed once and the read retried once", async () => {
  const { calls, fetch } = recording([
    Response.json({ detail: { code: "sign_in_required" } }, { status: 401 }),
    Response.json({ signed_in: true, subject: "u1", claims: { email: "a@x.com" } }),
  ]);
  const asked = [];
  const lodge = createLodgeClient({
    baseUrl: "https://lodge.test",
    appId: APP_ID,
    getToken: async ({ forceRefresh }) => {
      asked.push(forceRefresh);
      return forceRefresh ? "fresh.jwt.token" : "stale.jwt.token";
    },
    fetch,
  });

  const viewer = await lodge.getViewer();

  assert.deepEqual(viewer, {
    signedIn: true, subject: "u1", claims: { email: "a@x.com" },
    user: null, guest: null, keys: [], linkedRecord: null, linkedRecords: [], tiles: {},
    dependents: [],
  });
  assert.deepEqual(asked, [false, true]);
  assert.equal(calls[1].init.headers.Authorization, "Bearer fresh.jwt.token");
});

test("a second refusal is the caller's to handle", async () => {
  const { calls, fetch } = recording([
    Response.json({}, { status: 401 }),
    Response.json({}, { status: 401 }),
  ]);
  const lodge = createLodgeClient({
    baseUrl: "https://lodge.test",
    appId: APP_ID,
    getToken: () => "any.jwt.token",
    fetch,
  });

  await assert.rejects(lodge.getViewer(), (error) => error.status === 401);
  assert.equal(calls.length, 2);
});

test("an anonymous app sends no token, and other surfaces are refused", async () => {
  const { calls, fetch } = recording([Response.json({ signed_in: false, subject: null, claims: {} })]);
  const lodge = createLodgeClient({ baseUrl: "https://lodge.test", appId: APP_ID, fetch });

  assert.deepEqual(await lodge.getViewer(), { signedIn: false, tiles: {}, linkedRecords: [] });
  assert.equal(calls[0].init.headers.Authorization, undefined);
  assert.throws(
    () => createLodgeClient({ baseUrl: "https://lodge.test", appId: "exk_secret", fetch }),
    /appId must be/,
  );
});

test("entity search goes to the app's public network route", async () => {
  const { calls, fetch } = recording([Response.json({ results: [], total: 0 })]);
  const lodge = createLodgeClient({ baseUrl: "https://lodge.test", appId: APP_ID, fetch });

  await lodge.ontology.searchEntities({ query: "Boyd" });

  assert.equal(calls[0].url.pathname, `/api/public-apps/${APP_ID}/network/search`);
  assert.equal(calls[0].url.searchParams.get("project_id"), null);
});

test("the viewer lists every readable record linked to them", async () => {
  const record = { entity_id: "e1", entity_type: "staff_member", name: "Coach T" };
  const { fetch } = recording([
    Response.json({
      signed_in: true,
      subject: "u1",
      claims: {},
      linked_record: record,
      linked_records: [record, { entity_id: "e2", entity_type: "athlete", name: "Ada A." }],
    }),
  ]);
  const lodge = createLodgeClient({
    baseUrl: "https://lodge.test",
    appId: APP_ID,
    getToken: () => "user.jwt.token",
    fetch,
  });

  const viewer = await lodge.getViewer();

  assert.deepEqual(viewer.linkedRecord, {
    entityId: "e1", entityType: "staff_member", name: "Coach T",
  });
  assert.deepEqual(viewer.linkedRecords, [
    { entityId: "e1", entityType: "staff_member", name: "Coach T" },
    { entityId: "e2", entityType: "athlete", name: "Ada A." },
  ]);
});

const SOURCE = "11111111-2222-4333-8444-555555555555";

test("sources() lists the approved source projects the viewer read reports", async () => {
  const { calls, fetch } = recording([
    Response.json({ signed_in: false, source_project_ids: [SOURCE] }),
    Response.json({ signed_in: false }),
  ]);
  const lodge = createLodgeClient({ baseUrl: "https://lodge.test", appId: APP_ID, fetch });

  assert.deepEqual(await lodge.sources(), [SOURCE]);
  assert.equal(calls[0].url.pathname, `/api/public-apps/${APP_ID}/viewer`);
  assert.deepEqual(await lodge.sources(), []);
});

test("ontologyOf reads a source project by query and by path, and the own project by neither", async () => {
  const { calls, fetch } = recording([
    Response.json({ items: [], total: 0 }),
    Response.json({ entity_types: [], relationship_types: [], project_id: SOURCE }),
    Response.json({ items: [], total: 0 }),
  ]);
  const lodge = createLodgeClient({ baseUrl: "https://lodge.test", appId: APP_ID, fetch });

  await lodge.ontologyOf(SOURCE).listEntities({ limit: 5 });
  assert.equal(calls[0].url.pathname, `/api/public-apps/${APP_ID}/ontology/entities/page`);
  assert.equal(calls[0].url.searchParams.get("project_id"), SOURCE);

  await lodge.ontologyOf(SOURCE).listEntityTypes();
  assert.equal(calls[1].url.pathname, `/api/public-apps/${APP_ID}/ontology/effective`);
  assert.equal(calls[1].url.searchParams.get("project_id"), SOURCE);

  await lodge.ontologyOf("current").listEntities({ limit: 5 });
  assert.equal(calls[2].url.searchParams.get("project_id"), null);

  assert.throws(() => lodge.ontologyOf("not-a-project"), /must be a project id/);
});

test("listEntityTypes asks for edit locks only when withEditLocks is set", async () => {
  const property = { name: "stage", read_only_reason: "Lodge can read this sheet but not edit it." };
  const { calls, fetch } = recording([
    Response.json({ entity_types: [] }),
    Response.json({ entity_types: [{ name: "client", properties: [property] }] }),
  ]);
  const lodge = createLodgeClient({ baseUrl: "https://lodge.test", appId: APP_ID, fetch });

  await lodge.ontology.listEntityTypes();
  const types = await lodge.ontology.listEntityTypes({ withEditLocks: true });

  assert.equal(calls[0].url.searchParams.get("with_edit_locks"), null);
  assert.equal(calls[1].url.searchParams.get("with_edit_locks"), "true");
  assert.deepEqual(types[0].properties, [property]);
  await assert.rejects(lodge.ontology.listEntityTypes({ withEditLocks: "yes" }), /withEditLocks/);
});
