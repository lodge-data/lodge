import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { checkFunctionSource, loadFunctionsState, runCli } from "../dist/index.js";

function makeIo() {
  const out = [];
  const err = [];
  return {
    out,
    err,
    io: {
      out: (line) => out.push(line),
      err: (line) => err.push(line),
    },
  };
}

function makeTempDir() {
  return mkdtempSync(join(tmpdir(), "lodge-cli-fn-test-"));
}

test("checkFunctionSource blocks secrets, forbidden side-effect imports, eval/exec, denied packages, and Main push", () => {
  const dir = makeTempDir();
  try {
    mkdirSync(join(dir, "functions"), { recursive: true });
    writeFileSync(
      join(dir, "functions/bad_fn.py"),
      [
        "import requests",
        "from subprocess import Popen",
        'API_KEY = "exk_0123456789abcdef0123456789abcdef"',
        "def run(inputs):",
        "    return eval('1+1')",
        "",
      ].join("\n"),
      "utf8"
    );

    const res = checkFunctionSource({
      cwd: dir,
      branchId: null,
      skipSyntaxCheck: true,
      entry: {
        id: "fn-1",
        name: "bad_fn",
        projectId: "proj-1",
        localPath: "functions/bad_fn.py",
        sourceHash: "old",
        packageRequirements: ["evilpkg==1.0", "pendingpkg==2.0"],
        packageRequests: [
          { package_name: "evilpkg", version_specifier: "==1.0", status: "denied" },
          { package_name: "pendingpkg", version_specifier: "==2.0", status: "requested" },
        ],
      },
    });

    assert.equal(res.ok, false);
    const rules = new Set(res.issues.map((i) => i.rule));
    assert.ok(rules.has("branch_required"));
    assert.ok(rules.has("secret_detected"));
    assert.ok(rules.has("forbidden_side_effect_import"));
    assert.ok(rules.has("forbidden_dynamic_exec"));
    assert.ok(rules.has("package_denied"));
    assert.ok(rules.has("package_pending_approval"));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("end-to-end fn flow: pull -> edit -> test (sync + 409 async job fallback) -> push with branch fork ID tracking", async () => {
  const dir = makeTempDir();
  const requests = [];
  let previewPolls = 0;

  const mockServer = createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const rawBody = Buffer.concat(chunks).toString("utf8");
    const parsedBody = rawBody ? JSON.parse(rawBody) : null;
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    requests.push({
      method: req.method,
      path: url.pathname,
      branch: req.headers["x-lodge-branch-id"] ?? null,
      body: parsedBody,
    });

    const json = (status, body) => {
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(JSON.stringify(body));
    };

    if (url.pathname === "/api/agent-instructions") {
      return json(200, { topic: url.searchParams.get("topic"), available_topics: ["branches"], markdown: "Guide" });
    }
    if (url.pathname === "/api/projects/proj-1/ontology/effective") {
      return json(200, {
        project_id: "proj-1",
        entity_types: [{ name: "shipment", display_name: "Shipment", source: "project", deprecated: false, properties: [{ name: "eta", type: "datetime" }] }],
        relationship_types: [],
      });
    }
    if (url.pathname === "/api/ontology/operation-types") {
      return json(200, []);
    }
    if (url.pathname === "/api/ontology/functions" && req.method === "GET") {
      return json(200, [
        {
          id: "fn-main-1",
          name: "Score Delays",
          package_requirements: [],
          package_requests: [],
          source_code: "def run(inputs, settings):\n    return {'outputs': []}\n",
        },
      ]);
    }
    if (url.pathname === "/api/ontology/functions/fn-main-1/dry-run" && req.method === "POST") {
      return json(409, { detail: "Package-backed previews must use the cancellable dry-run-jobs endpoint" });
    }
    if (url.pathname === "/api/ontology/functions/fn-main-1/dry-run-jobs" && req.method === "POST") {
      return json(202, { id: "job-fn-1", function_id: "fn-main-1", status: "running", phase: "Executing", manifest: null });
    }
    if (url.pathname === "/api/ontology/functions/fn-main-1/dry-run-jobs/job-fn-1" && req.method === "GET") {
      previewPolls += 1;
      return json(200, {
        id: "job-fn-1",
        function_id: "fn-main-1",
        status: "succeeded",
        phase: "Completed",
        manifest: { outputs: [{ asset_kind: "datatable", rows: [{ id: 1 }, { id: 2 }] }] },
      });
    }
    if (url.pathname === "/api/ontology/functions/fn-main-1/source" && req.method === "PATCH") {
      return json(200, {
        id: "fn-branch-copy-2",
        name: "Score Delays",
        package_requirements: [],
        package_requests: [],
        source_code: parsedBody.source_code,
      });
    }
    json(404, { detail: `Unhandled ${url.pathname}` });
  });

  await new Promise((r) => mockServer.listen(0, "127.0.0.1", r));
  const { port } = mockServer.address();
  const baseUrl = `http://127.0.0.1:${port}`;

  try {
    // 1. Pull function + generated Python types
    const pullIo = makeIo();
    const pullCode = await runCli(
      ["fn", "pull", "--project", "proj-1", "--branch", "br-fn-1", "--url", baseUrl, "--api-key", "exk_test123", "--cwd", dir],
      pullIo.io
    );
    assert.equal(pullCode, 0, pullIo.err.join("\n"));
    assert.ok(existsSync(join(dir, "functions/score_delays.py")));
    assert.ok(existsSync(join(dir, "functions/lodge_types.py")));
    assert.match(readFileSync(join(dir, "functions/lodge_types.py"), "utf8"), /class ShipmentProperties/);

    // 2. Edit function locally and push with --test (triggers dry-run -> 409 -> dry-run-jobs -> PATCH)
    writeFileSync(
      join(dir, "functions/score_delays.py"),
      "def run(inputs, settings):\n    return {'outputs': [{'asset_kind': 'datatable', 'rows': [1, 2]}]}\n",
      "utf8"
    );
    const pushIo = makeIo();
    const pushCode = await runCli(
      ["fn", "push", "functions/score_delays.py", "--test", "--url", baseUrl, "--api-key", "exk_test123", "--cwd", dir],
      pushIo.io
    );
    assert.equal(pushCode, 0, pushIo.err.join("\n"));
    assert.equal(previewPolls, 1);
    assert.match(pushIo.out.join("\n"), /Dry-run succeeded: 1 output\(s\)/);
    assert.match(pushIo.out.join("\n"), /forked branch working copy fn-branch-copy-2/);

    // Verify tracked ID updated to the branch working copy ID
    const state = loadFunctionsState(dir);
    assert.equal(state.functions["functions/score_delays.py"].id, "fn-branch-copy-2");
    const patchReq = requests.find((r) => r.method === "PATCH");
    assert.equal(patchReq.branch, "br-fn-1");
  } finally {
    mockServer.close();
    rmSync(dir, { recursive: true, force: true });
  }
});
