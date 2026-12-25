/**
 * App Workspace commands: list, pull, check, push, publish, dev.
 */

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

import { fetchAgentGuideSections, writeAgentGuideFiles } from "./agent_guide.js";
import { collectWorkspaceFiles, runAppCheck } from "./app_check.js";
import { startLocalDevProxy } from "./app_dev.js";
import { LodgeApiError, type AppWorkspaceSummary, type LodgeClient } from "./client.js";
import {
  loadAppState,
  loadProjectConfig,
  saveAppState,
  saveProjectConfig,
  sha256Text,
} from "./config.js";
import { generateTypeScriptTypes, writeGeneratedTypesFile } from "./types_gen.js";

const VALID_ACCESS_MODES = new Set(["organization", "signed_in", "guest_link", "link"]);

export interface CliIo {
  out: (line: string) => void;
  err: (line: string) => void;
}

export async function cmdAppList(
  client: LodgeClient,
  projectId: string,
  branchId: string | null | undefined,
  io: CliIo
): Promise<void> {
  const apps = await client.listAppWorkspaces(projectId, branchId);
  if (apps.length === 0) {
    io.out("No App Workspaces found in this project.");
    return;
  }
  for (const app of apps) {
    const branchLabel = app.project_branch_id ? `branch=${app.project_branch_id.slice(0, 8)}` : "Main";
    io.out(`${app.id}  rev=${app.revision}  ${branchLabel}  ${app.name}`);
  }
}

async function resolveWorkspaceId(
  client: LodgeClient,
  projectId: string,
  ref: string,
  branchId?: string | null
): Promise<string> {
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(ref)) {
    return ref;
  }
  const apps: AppWorkspaceSummary[] = await client.listAppWorkspaces(projectId, branchId);
  const matches = apps.filter((a) => a.name.toLowerCase() === ref.toLowerCase());
  if (matches.length === 1 && matches[0]) return matches[0].id;
  if (matches.length > 1) {
    throw new Error(`Multiple App Workspaces named "${ref}". Specify the workspace UUID instead.`);
  }
  throw new Error(`App Workspace "${ref}" not found in project ${projectId}.`);
}

export async function cmdAppPull(
  client: LodgeClient,
  options: {
    cwd: string;
    projectId: string;
    workspaceRef: string;
    branchId?: string | null;
    branchName?: string | null;
    skipTypes?: boolean;
    skipGuide?: boolean;
  },
  io: CliIo
): Promise<void> {
  const workspaceId = await resolveWorkspaceId(
    client,
    options.projectId,
    options.workspaceRef,
    options.branchId
  );
  const ws = await client.getAppWorkspace(workspaceId, options.branchId);
  const root = resolve(options.cwd);

  const fileHashes: Record<string, string> = {};
  for (const [relPath, content] of Object.entries(ws.source_files)) {
    assertSafeRelativePath(relPath);
    const fullPath = join(root, relPath);
    mkdirSync(dirname(fullPath), { recursive: true });
    writeFileSync(fullPath, content, "utf8");
    fileHashes[relPath] = sha256Text(content);
  }
  for (const dir of ws.source_directories ?? []) {
    assertSafeRelativePath(dir);
    mkdirSync(join(root, dir), { recursive: true });
  }

  saveProjectConfig(
    {
      ...(loadProjectConfig(root) ?? { projectId: ws.project_id }),
      baseUrl: client.baseUrl,
      projectId: ws.project_id,
      branchId: options.branchId ?? ws.project_branch_id ?? null,
      branchName: options.branchName ?? null,
      typesPath: "src/lodge.generated.ts",
    },
    root
  );
  saveAppState(
    {
      workspaceId: ws.id,
      workspaceName: ws.name,
      projectId: ws.project_id,
      branchId: options.branchId ?? ws.project_branch_id ?? null,
      revision: ws.revision,
      directories: ws.source_directories ?? [],
      fileHashes,
    },
    root
  );

  io.out(
    `Pulled "${ws.name}" (${ws.id}, rev ${ws.revision}, ${Object.keys(ws.source_files).length} files) into ${root}`
  );
  for (const warning of ws.writeback_warnings ?? []) io.err(`Write-back warning: ${warning}`);
  if (ws.private_dependencies && ws.private_dependencies.length > 0) {
    io.err(
      `Warning: app references ${ws.private_dependencies.length} private asset(s) in My files (${ws.private_dependencies.map((d) => d.name ?? d.asset_id).join(", ")}). Move them to a shared folder before publishing.`
    );
  }

  if (!options.skipTypes) {
    try {
      const [ontology, operations] = await Promise.all([
        client.getEffectiveOntology(ws.project_id, options.branchId),
        client.listOperationTypes(ws.project_id, options.branchId),
      ]);
      const ts = generateTypeScriptTypes(ontology, operations, {
        branchId: options.branchId,
        branchName: options.branchName,
      });
      writeGeneratedTypesFile(join(root, "src/lodge.generated.ts"), ts);
      io.out(
        `Generated src/lodge.generated.ts (${ontology.entity_types.length} entity types, ${operations.length} operations)`
      );
    } catch (err) {
      io.err(
        `Note: skipped type generation (${err instanceof Error ? err.message : String(err)}). Run \`lodge types\` once permissions allow.`
      );
    }
  }

  if (!options.skipGuide) {
    let setupGoal: string | null = null;
    try {
      const setup = await client.getProjectSetup(ws.project_id);
      setupGoal = typeof setup.goal === "string" ? setup.goal : null;
    } catch {
      // Optional
    }
    const sections = await fetchAgentGuideSections(client);
    const { guidePath } = writeAgentGuideFiles(root, {
      projectId: ws.project_id,
      branchId: options.branchId ?? ws.project_branch_id ?? null,
      branchName: options.branchName ?? null,
      workspaceName: ws.name,
      typesRelativePath: "src/lodge.generated.ts",
      setupGoal,
      topicSections: sections,
    });
    io.out(`Updated agent best-practices guide at ${guidePath} and AGENTS.md`);
  }
}

export function cmdAppCheck(
  options: {
    cwd: string;
    branchId?: string | null;
    allowMain?: boolean;
    allowCustomStyling?: boolean;
    skipTypecheck?: boolean;
    strict?: boolean;
  },
  io: CliIo
): boolean {
  const result = runAppCheck(options);
  for (const issue of result.issues) {
    const prefix = issue.severity === "error" ? "ERROR" : "WARN ";
    io.err(`[${prefix}] (${issue.rule}) ${issue.path}: ${issue.message}`);
  }
  if (result.ok) {
    io.out(
      `lodge app check passed (${result.fileCount} files, ${result.cssLines} CSS lines, ${result.issues.length} warning(s)).`
    );
  }
  return result.ok;
}

export async function cmdAppPush(
  client: LodgeClient,
  options: {
    cwd: string;
    branchId?: string | null;
    allowMain?: boolean;
    allowCustomStyling?: boolean;
    skipCheck?: boolean;
    skipTypecheck?: boolean;
    strict?: boolean;
    verifyBuild?: boolean;
  },
  io: CliIo
): Promise<boolean> {
  const root = resolve(options.cwd);
  const state = loadAppState(root);
  if (!state) {
    throw new Error("No .lodge/app.json found. Run `lodge app pull <workspace>` first.");
  }
  const activeBranch = options.branchId !== undefined ? options.branchId : state.branchId ?? null;

  if (!options.skipCheck) {
    const ok = cmdAppCheck(
      {
        cwd: root,
        branchId: activeBranch,
        allowMain: options.allowMain,
        allowCustomStyling: options.allowCustomStyling,
        skipTypecheck: options.skipTypecheck,
        strict: options.strict,
      },
      io
    );
    if (!ok) {
      io.err("Aborted push: fix the check errors above (or pass `--allow-main` if targeting Main intentionally).");
      return false;
    }
  } else if (!activeBranch && !options.allowMain) {
    throw new Error(
      "Refusing to push directly to Main without `--allow-main`. Select a review branch via `lodge branch use <id>`."
    );
  }

  const localFiles = collectWorkspaceFiles(root);
  // Exclude generated local-only helper if it wasn't originally part of the workspace
  const filesUpsert: Record<string, string> = {};
  const nextHashes: Record<string, string> = {};
  for (const [relPath, content] of localFiles.entries()) {
    const hash = sha256Text(content);
    nextHashes[relPath] = hash;
    if (state.fileHashes[relPath] !== hash) {
      filesUpsert[relPath] = content;
    }
  }

  const deletePaths = Object.keys(state.fileHashes).filter((p) => !localFiles.has(p));
  if (Object.keys(filesUpsert).length === 0 && deletePaths.length === 0) {
    io.out(`No local source changes to push (rev ${state.revision}).`);
    return true;
  }

  let updated;
  try {
    updated = await client.patchAppWorkspace(
      state.workspaceId,
      {
        expected_revision: state.revision,
        ...(Object.keys(filesUpsert).length > 0 ? { files_upsert: filesUpsert } : {}),
        ...(deletePaths.length > 0 ? { delete_paths: deletePaths } : {}),
      },
      activeBranch
    );
  } catch (err) {
    if (err instanceof LodgeApiError && err.status === 409) {
      io.err(
        `Revision conflict (local rev ${state.revision} is stale): ${err.message}\nRun \`lodge app pull ${state.workspaceId}\` to reconcile before pushing.`
      );
      return false;
    }
    throw err;
  }

  saveAppState(
    {
      ...state,
      branchId: activeBranch,
      revision: updated.revision,
      fileHashes: nextHashes,
    },
    root
  );

  io.out(
    `Pushed ${Object.keys(filesUpsert).length} modified and ${deletePaths.length} deleted file(s) -> "${updated.name}" rev ${updated.revision} (${activeBranch ? `branch ${activeBranch}` : "Main"}).`
  );

  const findings = updated.source_findings ?? [];
  if (findings.length > 0) {
    io.err(`\nServer source_findings (${findings.length}):`);
    for (const f of findings) {
      io.err(`  - [${f.kind}] ${f.path}: ${f.message}`);
    }
    if (updated.source_findings_guidance) {
      io.err(`\nGuidance: ${updated.source_findings_guidance}`);
    }
    if (options.strict) {
      return false;
    }
  } else {
    io.out("Server source_findings: clean (0 findings).");
  }

  for (const warning of updated.writeback_warnings ?? []) io.err(`Write-back warning: ${warning}`);
  if (updated.private_dependencies && updated.private_dependencies.length > 0) {
    io.err(
      `Warning: app still references ${updated.private_dependencies.length} private asset(s) in My files.`
    );
  }

  if (options.verifyBuild) {
    const buildOk = await pollBuild(client, state.workspaceId, updated.revision, activeBranch, io);
    if (!buildOk) return false;
  }
  return true;
}

async function pollBuild(
  client: LodgeClient,
  workspaceId: string,
  revision: number,
  branchId: string | null,
  io: CliIo
): Promise<boolean> {
  const started = await client.startAppBuild(workspaceId, revision, branchId);
  io.out(`Started server build job ${started.job_id} for rev ${revision}...`);
  let current = started;
  const deadline = Date.now() + 180_000;
  while (current.status !== "complete" && current.status !== "completed" && current.status !== "succeeded" && current.status !== "failed" && current.status !== "cancelled") {
    if (Date.now() > deadline) {
      io.err(`Build job ${current.job_id} timed out after 180s (status=${current.status}).`);
      return false;
    }
    await new Promise((r) => setTimeout(r, 1500));
    current = await client.getAppBuild(workspaceId, started.job_id);
  }
  if (current.warnings && current.warnings.length > 0) {
    for (const w of current.warnings) io.err(`Build warning: ${w}`);
  }
  if (current.status === "failed" || current.status === "cancelled") {
    io.err(`Build ${current.status}: ${current.error ?? current.message}`);
    return false;
  }
  io.out(`Build succeeded (job ${current.job_id}, rev ${revision}).`);
  return true;
}

export async function cmdAppPublish(
  client: LodgeClient,
  options: {
    cwd: string;
    accessMode: string;
    confirmPublic?: boolean;
  },
  io: CliIo
): Promise<boolean> {
  const root = resolve(options.cwd);
  const state = loadAppState(root);
  if (!state) {
    throw new Error("No .lodge/app.json found. Run `lodge app pull <workspace>` first.");
  }
  if (!VALID_ACCESS_MODES.has(options.accessMode)) {
    throw new Error(
      `Invalid --access "${options.accessMode}". Choose one of: organization, signed_in, guest_link, link.`
    );
  }
  if (options.accessMode === "link" && !options.confirmPublic) {
    throw new Error(
      "Publishing with `--access link` opens the app to anyone with the URL. Re-run with `--confirm-public` to confirm."
    );
  }

  const started = await client.startAppBuild(state.workspaceId, state.revision, null);
  io.out(`Building "${state.workspaceName}" rev ${state.revision} (job ${started.job_id})...`);
  let current = started;
  const deadline = Date.now() + 180_000;
  while (current.status !== "complete" && current.status !== "completed" && current.status !== "succeeded" && current.status !== "failed" && current.status !== "cancelled") {
    if (Date.now() > deadline) {
      io.err(`Build job ${current.job_id} timed out.`);
      return false;
    }
    await new Promise((r) => setTimeout(r, 1500));
    current = await client.getAppBuild(state.workspaceId, started.job_id);
  }
  if (current.status === "failed" || current.status === "cancelled") {
    io.err(`Build ${current.status}: ${current.error ?? current.message}`);
    return false;
  }

  for (const warning of current.warnings ?? []) io.err(`Build warning: ${warning}`);
  await client.setPublicationAccess(state.workspaceId, options.accessMode);
  const published = await client.publishAppBuild(state.workspaceId, started.job_id, {});
  for (const warning of published.writeback_warnings ?? []) {
    if (!current.warnings?.includes(warning)) io.err(`Write-back warning: ${warning}`);
  }
  io.out(
    `Published "${state.workspaceName}" rev ${state.revision} (access=${options.accessMode})${published.url ? ` -> ${published.url}` : ""}`
  );
  return true;
}

export async function cmdAppDev(
  options: {
    cwd: string;
    baseUrl: string;
    apiKey: string;
    branchId?: string | null;
    port?: number;
    spawnVite?: boolean;
  },
  io: CliIo
): Promise<void> {
  const proxy = await startLocalDevProxy({
    baseUrl: options.baseUrl,
    apiKey: options.apiKey,
    branchId: options.branchId,
    port: options.port ?? 4179,
  });
  io.out(`Lodge local auth proxy listening at ${proxy.url} (127.0.0.1 only; API key stays server-side)`);
  io.out(`Upstream: ${options.baseUrl} | Branch: ${options.branchId ?? "Main"}`);
  io.out(`Point @lodge-labs/sdk baseUrl at ${proxy.url} during local development.`);

  const viteBin = join(resolve(options.cwd), "node_modules", ".bin", "vite");
  if (options.spawnVite && existsSync(viteBin)) {
    io.out("Starting local Vite dev server...");
    const child = spawn(viteBin, [], {
      cwd: resolve(options.cwd),
      stdio: "inherit",
      env: {
        ...process.env,
        VITE_LODGE_PROXY_URL: proxy.url,
      },
    });
    await new Promise<void>((res) => child.on("exit", () => res()));
    proxy.server.close();
    return;
  }

  await new Promise<void>((res) => {
    const shutdown = (): void => {
      proxy.server.close(() => res());
    };
    process.once("SIGINT", shutdown);
    process.once("SIGTERM", shutdown);
  });
}

function assertSafeRelativePath(relPath: string): void {
  const normalized = relPath.replace(/\\/g, "/");
  if (
    normalized.startsWith("/") ||
    normalized.split("/").some((part) => part === ".." || part === "")
  ) {
    throw new Error(`Unsafe workspace path refused: ${relPath}`);
  }
}
