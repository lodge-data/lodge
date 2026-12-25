import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import {
  auditBranchChanges,
  generatePythonTypes,
  generateTypeScriptTypes,
  runAppCheck,
  runCli,
  startLocalDevProxy,
  writeAgentGuideFiles,
} from "../dist/index.js";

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
  return mkdtempSync(join(tmpdir(), "lodge-cli-test-"));
}

test("generateTypeScriptTypes and generatePythonTypes emit strict entity and operation contracts", () => {
  const ontology = {
    project_id: "proj-1",
    entity_types: [
      {
        name: "compliance_item",
        display_name: "Compliance Item",
        source: "project",
        deprecated: false,
        properties: [
          { name: "status", type: "enum", enum_values: ["pending", "verified"], required: true, nullable: false },
          { name: "due_date", type: "date", required: false },
          { name: "score", type: "number", is_timeseries: true },
        ],
      },
      {
        name: "old_type",
        display_name: "Deprecated",
        source: "project",
        deprecated: true,
        properties: [],
      },
    ],
    relationship_types: [
      { name: "compliance_item_for_athlete", display_name: "Compliance", source: "project", deprecated: false, properties: [] },
    ],
  };
  const operations = [
    {
      id: "op-1",
      name: "mark_compliance_verified",
      display_name: "Mark compliance verified",
      target_entity_type: "compliance_item",
      allowed_source_states: ["submitted"],
      resulting_state: "verified",
      parameter_schema: {
        type: "object",
        required: ["verified_by_note"],
        properties: {
          verified_by_note: { type: "string" },
          waiver: { type: "boolean" },
        },
      },
    },
  ];

  const ts = generateTypeScriptTypes(ontology, operations, { branchName: "Touchpoints" });
  assert.match(ts, /export interface ComplianceItemProperties/);
  assert.match(ts, /status: "pending" \| "verified";/);
  assert.match(ts, /export interface MarkComplianceVerifiedParameters/);
  assert.match(ts, /verified_by_note: string;/);
  assert.match(ts, /waiver\?: boolean;/);
  assert.doesNotMatch(ts, /OldTypeProperties/);

  const py = generatePythonTypes(ontology, operations, { branchName: "Touchpoints" });
  assert.match(py, /class ComplianceItemProperties\(TypedDict, total=False\):/);
  assert.match(py, /Literal\["pending", "verified"\]/);
  assert.match(py, /OperationName = Literal\["mark_compliance_verified"\]/);
});

test("writeAgentGuideFiles creates .lodge/AGENT_GUIDE.md and updates AGENTS.md idempotently", () => {
  const dir = makeTempDir();
  try {
    writeFileSync(join(dir, "AGENTS.md"), "# Team Rules\n\nExisting custom notes.\n", "utf8");
    const ctx = {
      projectId: "proj-1",
      projectName: "Acme Ops",
      branchId: "br-1",
      branchName: "Touchpoints",
      workspaceName: "Acme Internal Ops",
      typesRelativePath: "src/lodge.generated.ts",
      setupGoal: "Track athlete touchpoints and compliance items.",
      topicSections: [{ topic: "apps", markdown: "## Native styling\nUse Lodge tokens." }],
    };

    const first = writeAgentGuideFiles(dir, ctx);
    assert.ok(existsSync(first.guidePath));
    const guide = readFileSync(first.guidePath, "utf8");
    assert.match(guide, /Track athlete touchpoints and compliance items\./);
    assert.match(guide, /never leave generic `Ontology Operation` drafts/);
    assert.match(guide, /Use Lodge tokens\./);

    // Second write must stay idempotent and preserve existing AGENTS.md content
    writeAgentGuideFiles(dir, ctx);
    const agents = readFileSync(join(dir, "AGENTS.md"), "utf8");
    assert.match(agents, /Existing custom notes\./);
    assert.equal(agents.split("<!-- lodge-cli:start -->").length - 1, 1);
    assert.ok(existsSync(join(dir, "CLAUDE.md")));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("runAppCheck blocks secrets, unpinned deps, Node imports, Main push, and warns on heavy CSS & manual model.ts", () => {
  const dir = makeTempDir();
  try {
    writeFileSync(
      join(dir, "package.json"),
      JSON.stringify({
        name: "bad-app",
        dependencies: {
          react: "^19.0.0",
          "@lodge/sdk": "0.1.0",
          tailwindcss: "4.0.0",
        },
      }),
      "utf8"
    );
    writeFileSync(
      join(dir, "src_bad.ts"),
      `import fs from "node:fs";\nconst key = "exk_0123456789abcdef0123456789abcdef";\nupdateEntity("123", { a: 1 });\n`,
      "utf8"
    );
    writeFileSync(join(dir, "model.ts"), "export interface Foo { id: string }\n", "utf8");
    const bigCss = Array.from({ length: 260 }, (_, i) => `.c${i} { color: #123456; }`).join("\n");
    writeFileSync(join(dir, "styles.css"), `body { font-family: "Comic Sans MS"; }\n${bigCss}\n`, "utf8");

    const res = runAppCheck({ cwd: dir, branchId: null, skipTypecheck: true });
    assert.equal(res.ok, false);
    const rules = new Set(res.issues.map((i) => i.rule));
    assert.ok(rules.has("branch_required"));
    assert.ok(rules.has("unpinned_dependency"));
    assert.ok(rules.has("forbidden_builtin_dependency"));
    assert.ok(rules.has("secret_detected"));
    assert.ok(rules.has("node_only_import"));
    assert.ok(rules.has("hardcoded_palette_color"));
    assert.ok(rules.has("custom_font_override"));
    assert.ok(rules.has("excessive_custom_css"));
    assert.ok(rules.has("missing_generated_types"));
    assert.ok(rules.has("prefer_governed_operations"));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("auditBranchChanges flags unnamed Ontology Operation drafts, unstaged changes, and untested ops", () => {
  const audit = auditBranchChanges(
    [
      { id: "1", resource_kind: "ontology_operation", resource_id: "r1", display_name: "Ontology Operation", change_type: "created", staged: false },
      { id: "2", resource_kind: "ontology_operation", resource_id: "r2", display_name: "Add compliance item", change_type: "created", staged: false },
      { id: "3", resource_kind: "ontology_operation", resource_id: "r3", display_name: "Log touchpoint", change_type: "created", staged: true },
    ],
    new Set(["log touchpoint"])
  );
  assert.equal(audit.unnamedOperations.length, 1);
  assert.equal(audit.unstagedCount, 2);
  assert.deepEqual(audit.untestedOperations, ["Add compliance item"]);
});

test("end-to-end CLI flow: pull -> edit -> push (delta + findings + verify-build) -> branch diff -> publish guard", async () => {
  const dir = makeTempDir();
  const requests = [];
  let workspaceRev = 44;
  let storedFiles = {
    "package.json": JSON.stringify({ dependencies: { react: "19.2.5" } }, null, 2),
    "src/App.tsx": "export function App() { return <main className=\"bg-background\">Hi</main>; }\n",
  };

  const mockServer = createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const rawBody = Buffer.concat(chunks).toString("utf8");
    const parsedBody = rawBody ? JSON.parse(rawBody) : null;
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    requests.push({
      method: req.method,
      path: url.pathname,
      query: Object.fromEntries(url.searchParams.entries()),
      branch: req.headers["x-lodge-branch-id"] ?? null,
      auth: req.headers.authorization ?? null,
      body: parsedBody,
    });

    const json = (status, body) => {
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(JSON.stringify(body));
    };

    if (url.pathname === "/api/auth/me") {
      return json(200, { email: "ops@acme.example", granted_scopes: ["read:apps", "write:apps"] });
    }
    if (url.pathname === "/api/projects/proj-1/setup") {
      return json(200, { goal: "Manage athlete touchpoints" });
    }
    if (url.pathname === "/api/agent-instructions") {
      return json(200, {
        topic: url.searchParams.get("topic"),
        available_topics: ["apps", "branches", "access", "library"],
        markdown: `Canonical guide for ${url.searchParams.get("topic") ?? "default"}`,
      });
    }
    if (url.pathname === "/api/projects/proj-1/ontology/effective") {
      return json(200, {
        project_id: "proj-1",
        entity_types: [{ name: "athlete", display_name: "Athlete", source: "project", deprecated: false, properties: [{ name: "full_name", type: "string" }] }],
        relationship_types: [],
      });
    }
    if (url.pathname === "/api/ontology/operation-types") {
      return json(200, [{ id: "op-1", name: "log_touchpoint", display_name: "Log touchpoint", target_entity_type: "athlete", parameter_schema: {} }]);
    }
    if (url.pathname === "/api/ontology/operation-runs") {
      return json(200, []);
    }
    if (url.pathname === "/api/app-workspaces" && req.method === "GET") {
      return json(200, [{ id: "ws-1", project_id: "proj-1", project_branch_id: "br-1", name: "Acme Internal Ops", revision: workspaceRev }]);
    }
    if (url.pathname === "/api/app-workspaces/ws-1" && req.method === "GET") {
      return json(200, {
        id: "ws-1",
        project_id: "proj-1",
        project_branch_id: "br-1",
        name: "Acme Internal Ops",
        revision: workspaceRev,
        source_files: storedFiles,
        source_directories: [],
        dependencies: { react: "19.2.5" },
      });
    }
    if (url.pathname === "/api/app-workspaces/ws-1" && req.method === "PATCH") {
      workspaceRev += 1;
      storedFiles = { ...storedFiles, ...(parsedBody.files_upsert ?? {}) };
      return json(200, {
        id: "ws-1",
        project_id: "proj-1",
        project_branch_id: "br-1",
        name: "Acme Internal Ops",
        revision: workspaceRev,
        source_files: storedFiles,
        source_directories: [],
        dependencies: { react: "19.2.5" },
        source_findings: [],
        source_findings_guidance: null,
      });
    }
    if (url.pathname === "/api/app-workspaces/ws-1/publication/builds" && req.method === "POST") {
      return json(202, { job_id: "job-1", workspace_id: "ws-1", revision: workspaceRev, status: "complete", phase: "done", message: "ok", warnings: ["Edits stay in Lodge only"] });
    }
    if (url.pathname === "/api/app-workspaces/ws-1/publication/access" && req.method === "PUT") {
      assert.deepEqual(parsedBody, { mode: "organization" });
      return json(200, { mode: parsedBody.mode });
    }
    if (url.pathname === "/api/app-workspaces/ws-1/publication/builds/job-1/publish" && req.method === "POST") {
      assert.deepEqual(parsedBody, {});
      return json(200, { url: "https://lodge.example.com/a/tok123" });
    }
    if (url.pathname === "/api/admin/pipelines/branches/br-1/changes") {
      return json(200, [
        { id: "c1", resource_kind: "ontology_operation", resource_id: "r1", display_name: "Ontology Operation", change_type: "created", staged: false },
      ]);
    }
    json(404, { detail: `Unhandled mock path ${url.pathname}` });
  });

  await new Promise((r) => mockServer.listen(0, "127.0.0.1", r));
  const { port } = mockServer.address();
  const baseUrl = `http://127.0.0.1:${port}`;

  try {
    // 1. Pull app workspace
    const pullIo = makeIo();
    const pullCode = await runCli(
      ["app", "pull", "Acme Internal Ops", "--project", "proj-1", "--branch", "br-1", "--url", baseUrl, "--api-key", "exk_testkey123", "--cwd", dir],
      pullIo.io
    );
    assert.equal(pullCode, 0, pullIo.err.join("\n"));
    assert.ok(existsSync(join(dir, "src/App.tsx")));
    assert.ok(existsSync(join(dir, "src/lodge.generated.ts")));
    assert.ok(existsSync(join(dir, ".lodge/AGENT_GUIDE.md")));
    assert.ok(existsSync(join(dir, "AGENTS.md")));

    // 2. Modify only src/App.tsx and push with --verify-build
    writeFileSync(
      join(dir, "src/App.tsx"),
      'export function App() { return <main className="bg-background">Updated</main>; }\n',
      "utf8"
    );
    const pushIo = makeIo();
    const pushCode = await runCli(
      ["app", "push", "--verify-build", "--skip-typecheck", "--url", baseUrl, "--api-key", "exk_testkey123", "--cwd", dir],
      pushIo.io
    );
    assert.equal(pushCode, 0, pushIo.err.join("\n"));
    const patchReq = requests.find((r) => r.method === "PATCH" && r.path === "/api/app-workspaces/ws-1");
    assert.ok(patchReq);
    assert.equal(patchReq.branch, "br-1");
    assert.equal(patchReq.body.expected_revision, 44);
    // Only changed files uploaded (src/App.tsx and generated src/lodge.generated.ts), never unchanged package.json
    assert.equal("package.json" in patchReq.body.files_upsert, false);
    assert.equal("src/App.tsx" in patchReq.body.files_upsert, true);

    // 3. Branch diff warns on generic Ontology Operation entry
    const diffIo = makeIo();
    const diffCode = await runCli(
      ["branch", "diff", "--url", baseUrl, "--api-key", "exk_testkey123", "--cwd", dir],
      diffIo.io
    );
    assert.equal(diffCode, 0);
    assert.match(diffIo.err.join("\n"), /generic "Ontology Operation" branch/);

    // 4. Public publish refused without --confirm-public, organization publish succeeds
    const pubFailIo = makeIo();
    const pubFailCode = await runCli(
      ["app", "publish", "--access", "link", "--url", baseUrl, "--api-key", "exk_testkey123", "--cwd", dir],
      pubFailIo.io
    );
    assert.equal(pubFailCode, 1);
    assert.match(pubFailIo.err.join("\n"), /--confirm-public/);

    const pubOkIo = makeIo();
    const pubOkCode = await runCli(
      ["app", "publish", "--access", "organization", "--url", baseUrl, "--api-key", "exk_testkey123", "--cwd", dir],
      pubOkIo.io
    );
    assert.equal(pubOkCode, 0, pubOkIo.err.join("\n"));
    assert.match(pubOkIo.err.join("\n"), /Edits stay in Lodge only/);
    assert.match(pubOkIo.out.join("\n"), /https:\/\/lodge\.example\.com\/a\/tok123/);
  } finally {
    mockServer.close();
    rmSync(dir, { recursive: true, force: true });
  }
});

test("startLocalDevProxy keeps API key server-side and blocks cross-origin and non-API paths", async () => {
  let seenAuth = null;
  let seenBranch = null;
  const upstream = createServer((req, res) => {
    seenAuth = req.headers.authorization ?? null;
    seenBranch = req.headers["x-lodge-branch-id"] ?? null;
    res.writeHead(200, { "Content-Type": "application/json", "Set-Cookie": "secret=1" });
    res.end(JSON.stringify({ ok: true }));
  });
  await new Promise((r) => upstream.listen(0, "127.0.0.1", r));
  const upPort = upstream.address().port;

  const proxy = await startLocalDevProxy({
    baseUrl: `http://127.0.0.1:${upPort}`,
    apiKey: "exk_secret_server_side_only",
    branchId: "br-42",
    port: 0,
  });

  try {
    // Valid localhost /api/* request injects Bearer + branch and strips Set-Cookie
    const okRes = await fetch(`${proxy.url}/api/auth/me`, {
      headers: { Origin: "http://localhost:5173" },
    });
    assert.equal(okRes.status, 200);
    assert.equal(seenAuth, "Bearer exk_secret_server_side_only");
    assert.equal(seenBranch, "br-42");
    assert.equal(okRes.headers.get("set-cookie"), null);

    // Cross-origin browser request refused
    const badOrigin = await fetch(`${proxy.url}/api/auth/me`, {
      headers: { Origin: "https://evil.example.com" },
    });
    assert.equal(badOrigin.status, 403);

    // Non-/api path refused
    const badPath = await fetch(`${proxy.url}/admin/secrets`);
    assert.equal(badPath.status, 403);
  } finally {
    proxy.server.close();
    upstream.close();
  }
});
