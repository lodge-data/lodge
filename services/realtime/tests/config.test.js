import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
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

test("realtime reads its token from a file when none is set directly", (t) => {
  const folder = mkdtempSync(join(tmpdir(), "realtime-token-"));
  t.after(() => rmSync(folder, { recursive: true }));
  const file = join(folder, "token");
  writeFileSync(file, "generated\n");

  assert.equal(readConfig({ REALTIME_SERVICE_TOKEN_FILE: file }).serviceToken, "generated");
  assert.equal(
    readConfig({ REALTIME_SERVICE_TOKEN_FILE: file, REALTIME_SERVICE_TOKEN: "set" }).serviceToken,
    "set",
  );
});
