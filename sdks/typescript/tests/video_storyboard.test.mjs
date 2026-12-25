import assert from "node:assert/strict";
import test from "node:test";

import {
  configureAppSdk,
  getVideoStoryboard,
  getVideoStoryboardSheet,
} from "../dist/index.js";

const project = "00000000-0000-4000-8000-000000000100";
const file = "00000000-0000-4000-8000-000000000101";

function serve(respond) {
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: project,
    fetch: async (url, init) => {
      requests.push({ url: new URL(url), headers: new Headers(init?.headers) });
      return respond(new URL(url));
    },
  });
  return requests;
}

const json = (body) =>
  new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });

test("reads a ready storyboard manifest in camelCase", async () => {
  const requests = serve(() =>
    json({
      status: "ready",
      version: 1,
      tile_width: 240,
      tile_height: 135,
      columns: 10,
      rows: 10,
      times: [0, 2.5, 5],
      sheet_count: 1,
      overview: [0, 2],
    }),
  );
  assert.deepEqual(await getVideoStoryboard(file), {
    status: "ready",
    tileWidth: 240,
    tileHeight: 135,
    columns: 10,
    rows: 10,
    times: [0, 2.5, 5],
    sheetCount: 1,
    overview: [0, 2],
  });
  assert.equal(requests[0].url.pathname, `/api/projects/${project}/files/${file}/storyboard`);
});

test("passes pending and unavailable through and rejects an unknown status", async () => {
  let body = { status: "pending" };
  serve(() => json(body));
  assert.deepEqual(await getVideoStoryboard(file), { status: "pending" });
  body = { status: "unavailable" };
  assert.deepEqual(await getVideoStoryboard(file), { status: "unavailable" });
  body = { status: "building" };
  await assert.rejects(getVideoStoryboard(file), /Unexpected storyboard status: building/);
  await assert.rejects(getVideoStoryboard("bad"), /fileId must be a UUID/);
});

test("reads one sheet as bytes and refuses a missing or invalid sheet", async () => {
  const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xe0]);
  const requests = serve((url) =>
    url.pathname.endsWith("/storyboard/3")
      ? new Response(jpeg, { headers: { "content-type": "image/jpeg" } })
      : new Response("missing", { status: 404 }),
  );
  const sheet = await getVideoStoryboardSheet(file, 3);
  assert.equal(sheet.contentType, "image/jpeg");
  assert.deepEqual(new Uint8Array(sheet.buffer), jpeg);
  assert.equal(requests[0].url.pathname, `/api/projects/${project}/files/${file}/storyboard/3`);
  await assert.rejects(getVideoStoryboardSheet(file, 4), /Storyboard sheet 4 is not available \(HTTP 404\)/);
  await assert.rejects(getVideoStoryboardSheet(file, -1), /sheet must be between 0 and 99999/);
  await assert.rejects(getVideoStoryboardSheet(file, 1.5), /sheet must be an integer/);
  await assert.rejects(getVideoStoryboardSheet(file), /sheet is required/);
  assert.equal(requests.length, 2);
});
