import assert from "node:assert/strict";
import test from "node:test";
import { readConfig } from "../src/config.js";

test("realtime shares the deployment service identity", () => {
  assert.equal(
    readConfig({ LODGE_REALTIME_SERVICE_TOKEN: "deployment" }).serviceToken,
    "deployment",
  );
  assert.equal(
    readConfig({
      LODGE_REALTIME_SERVICE_TOKEN: "deployment",
      REALTIME_SERVICE_TOKEN: "sidecar",
    }).serviceToken,
    "sidecar",
  );
  assert.equal(readConfig({}).serviceToken, "");
});
