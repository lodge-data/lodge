import assert from "node:assert/strict";
import test from "node:test";

import { configureAppSdk, listVideos } from "../dist/index.js";

test("lists and continues the caller's videos through the native-compatible SDK", async () => {
  const project = "00000000-0000-4000-8000-000000000100";
  const cursor = "00000000-0000-4000-8000-000000000101";
  const folder = "00000000-0000-4000-8000-000000000102";
  const requests = [];
  configureAppSdk({
    baseUrl: "https://lodge.example",
    projectId: project,
    fetch: async (url) => {
      requests.push(new URL(url));
      return new Response("[]", { headers: { "content-type": "application/json" } });
    },
  });
  assert.deepEqual(await listVideos({ ownedInFolder: folder, limit: 500, after: cursor }), []);
  assert.equal(requests[0].searchParams.get("owned_in_folder"), folder);
  assert.equal(requests[0].searchParams.get("limit"), "500");
  assert.equal(requests[0].searchParams.get("after"), cursor);
  assert.deepEqual(await listVideos({ inFolder: folder, limit: 500, after: cursor }), []);
  assert.equal(requests[1].searchParams.get("in_folder"), folder);
  assert.equal(requests[1].searchParams.get("after"), cursor);
  await assert.rejects(listVideos({ after: cursor }), /after requires a folder/);
  await assert.rejects(listVideos({ ownedInFolder: folder, after: "bad" }), /after must be a UUID/);
  await assert.rejects(listVideos({ ownedInFolder: "bad" }), /ownedInFolder must be a UUID/);
  await assert.rejects(listVideos({ inFolder: "bad" }), /inFolder must be a UUID/);
  await assert.rejects(listVideos({ ownedInFolder: folder, inFolder: folder }), /one folder filter/);
  assert.equal(requests.length, 2);
});
