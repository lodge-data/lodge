/**
 * Local Python Ontology Function workflow: list, pull, check, test, push.
 *
 * Syncs Lodge project functions to `functions/<slug>.py`, runs local checks
 * (`fn_check.ts`), executes Lodge's remote dry-run (automatically falling back
 * to durable `dry-run-jobs` for package-backed functions), and saves updates to
 * the active review branch while tracking branch copy-on-write IDs.
 */

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

import { fetchAgentGuideSections, writeAgentGuideFiles } from "./agent_guide.js";
import type { CliIo } from "./app_commands.js";
import {
  LodgeApiError,
  type FunctionDryRunManifest,
  type LodgeClient,
  type ProjectFunctionRead,
} from "./client.js";
import {
  loadFunctionsState,
  loadProjectConfig,
  saveFunctionsState,
  saveProjectConfig,
  sha256Text,
  type TrackedFunctionEntry,
} from "./config.js";
import { checkFunctionSource } from "./fn_check.js";
import { generatePythonTypes, writeGeneratedTypesFile } from "./types_gen.js";

export * from "./fn_check.js";

function slugifyFunctionName(name: string): string {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return slug || "lodge_function";
}

function findTrackedFunction(cwd: string, ref: string): TrackedFunctionEntry {
  const root = resolve(cwd);
  const state = loadFunctionsState(root);
  const entries = Object.values(state.functions);
  if (entries.length === 0) {
    throw new Error("No tracked functions in .lodge/functions.json. Run `lodge fn pull` first.");
  }
  const normalizedRel = relative(root, resolve(root, ref)).replace(/\\/g, "/");
  const match = entries.find(
    (e) =>
      e.id === ref ||
      e.name.toLowerCase() === ref.toLowerCase() ||
      e.localPath === ref ||
      e.localPath === normalizedRel
  );
  if (!match) {
    const names = entries.map((e) => `${e.name} (${e.localPath})`).join(", ");
    throw new Error(`Tracked function "${ref}" not found. Available: ${names}`);
  }
  return match;
}

export async function cmdFnList(
  client: LodgeClient,
  projectId: string,
  branchId: string | null | undefined,
  io: CliIo
): Promise<void> {
  const fns = await client.listFunctions(projectId, branchId);
  if (fns.length === 0) {
    io.out("No Python ontology functions found in this project.");
    return;
  }
  for (const fn of fns) {
    const pkgs = fn.package_requirements?.length
      ? `  pkgs=[${fn.package_requirements.join(", ")}]`
      : "";
    const pending = (fn.package_requests ?? []).filter((r) => r.status !== "approved");
    const statusNote = pending.length
      ? `  (${pending.map((r) => `${r.package_name}:${r.status}`).join(", ")})`
      : "";
    io.out(`${fn.id}  ${fn.name}${pkgs}${statusNote}`);
  }
}

export async function cmdFnPull(
  client: LodgeClient,
  options: {
    cwd: string;
    projectId: string;
    ref?: string;
    branchId?: string | null;
    branchName?: string | null;
    skipTypes?: boolean;
    skipGuide?: boolean;
  },
  io: CliIo
): Promise<void> {
  const root = resolve(options.cwd);
  const all = await client.listFunctions(options.projectId, options.branchId);
  let selected: ProjectFunctionRead[] = all;
  if (options.ref) {
    const refLower = options.ref.toLowerCase();
    selected = all.filter((f) => f.id === options.ref || f.name.toLowerCase() === refLower);
    if (selected.length === 0) {
      throw new Error(`Function "${options.ref}" not found in project ${options.projectId}.`);
    }
  }
  if (selected.length === 0) {
    io.out("No Python ontology functions found to pull.");
    return;
  }

  const state = loadFunctionsState(root);
  const usedPaths = new Set<string>();
  for (const fn of selected) {
    let relPath = `functions/${slugifyFunctionName(fn.name)}.py`;
    if (usedPaths.has(relPath)) {
      relPath = `functions/${slugifyFunctionName(fn.name)}_${fn.id.slice(0, 8)}.py`;
    }
    usedPaths.add(relPath);
    const fullPath = join(root, relPath);
    mkdirSync(dirname(fullPath), { recursive: true });
    writeFileSync(fullPath, fn.source_code, "utf8");
    state.functions[relPath] = {
      id: fn.id,
      name: fn.name,
      projectId: options.projectId,
      branchId: options.branchId ?? null,
      localPath: relPath,
      sourceHash: sha256Text(fn.source_code),
      packageRequirements: fn.package_requirements ?? [],
      packageRequests: (fn.package_requests ?? []).map((r) => ({
        package_name: r.package_name,
        version_specifier: r.version_specifier ?? null,
        status: r.status,
      })),
    };
    io.out(`Pulled function "${fn.name}" (${fn.id}) -> ${relPath}`);
  }
  saveFunctionsState(state, root);

  saveProjectConfig(
    {
      ...(loadProjectConfig(root) ?? { projectId: options.projectId }),
      baseUrl: client.baseUrl,
      projectId: options.projectId,
      branchId: options.branchId ?? null,
      branchName: options.branchName ?? null,
    },
    root
  );

  if (!options.skipTypes) {
    try {
      const [ontology, operations] = await Promise.all([
        client.getEffectiveOntology(options.projectId, options.branchId),
        client.listOperationTypes(options.projectId, options.branchId),
      ]);
      const py = generatePythonTypes(ontology, operations, {
        branchId: options.branchId,
        branchName: options.branchName,
      });
      writeGeneratedTypesFile(join(root, "functions/lodge_types.py"), py);
      io.out(
        `Generated functions/lodge_types.py (${ontology.entity_types.length} entity types, ${operations.length} operations)`
      );
    } catch (err) {
      io.err(
        `Note: skipped Python type generation (${err instanceof Error ? err.message : String(err)}).`
      );
    }
  }

  if (!options.skipGuide) {
    const sections = await fetchAgentGuideSections(client, ["branches", "access", "library"]);
    writeAgentGuideFiles(root, {
      projectId: options.projectId,
      branchId: options.branchId ?? null,
      branchName: options.branchName ?? null,
      typesRelativePath: "functions/lodge_types.py",
      topicSections: sections,
    });
  }
}

export function cmdFnCheck(
  options: {
    cwd: string;
    ref?: string;
    branchId?: string | null;
    allowMain?: boolean;
    skipSyntaxCheck?: boolean;
    strict?: boolean;
  },
  io: CliIo
): boolean {
  const root = resolve(options.cwd);
  const entries = options.ref
    ? [findTrackedFunction(root, options.ref)]
    : Object.values(loadFunctionsState(root).functions);
  if (entries.length === 0) {
    throw new Error("No tracked functions in .lodge/functions.json. Run `lodge fn pull` first.");
  }

  let allOk = true;
  for (const entry of entries) {
    const res = checkFunctionSource({
      cwd: root,
      entry,
      branchId: options.branchId,
      allowMain: options.allowMain,
      skipSyntaxCheck: options.skipSyntaxCheck,
      strict: options.strict,
    });
    for (const issue of res.issues) {
      const prefix = issue.severity === "error" ? "ERROR" : "WARN ";
      io.err(`[${prefix}] (${issue.rule}) ${issue.path}: ${issue.message}`);
    }
    if (!res.ok) allOk = false;
  }
  if (allOk) {
    io.out(`lodge fn check passed (${entries.length} function(s)).`);
  }
  return allOk;
}

function readJsonFileOption<T>(cwd: string, filePath: string | undefined, fallback: T): T {
  if (!filePath) return fallback;
  return JSON.parse(readFileSync(resolve(cwd, filePath), "utf8")) as T;
}

function printManifestSummary(manifest: FunctionDryRunManifest | null | undefined, io: CliIo): void {
  const outputs = manifest?.outputs ?? [];
  io.out(`Dry-run succeeded: ${outputs.length} output(s)`);
  for (const out of outputs) {
    const rowCount = Array.isArray(out.rows) ? `${out.rows.length} row(s)` : "no rows";
    io.out(`  - asset_kind=${out.asset_kind} (${rowCount})`);
  }
}

export async function cmdFnTest(
  client: LodgeClient,
  options: {
    cwd: string;
    ref: string;
    branchId?: string | null;
    inputsPath?: string;
    settingsPath?: string;
    forceAsync?: boolean;
    skipSyntaxCheck?: boolean;
  },
  io: CliIo
): Promise<boolean> {
  const root = resolve(options.cwd);
  const entry = findTrackedFunction(root, options.ref);
  const check = checkFunctionSource({
    cwd: root,
    entry,
    branchId: options.branchId ?? entry.branchId ?? null,
    allowMain: true,
    skipSyntaxCheck: options.skipSyntaxCheck,
  });
  for (const issue of check.issues) {
    io.err(
      `[${issue.severity === "error" ? "ERROR" : "WARN "}] (${issue.rule}) ${issue.path}: ${issue.message}`
    );
  }
  if (!check.ok) {
    io.err("Aborted dry-run: fix local function check errors first.");
    return false;
  }

  const inputs = readJsonFileOption<Array<Record<string, unknown>>>(root, options.inputsPath, []);
  const settings = readJsonFileOption<Record<string, unknown>>(root, options.settingsPath, {});
  const branchId = options.branchId !== undefined ? options.branchId : (entry.branchId ?? null);
  const payload = { source_code: check.sourceCode, settings, inputs };

  const useAsync = options.forceAsync || entry.packageRequirements.length > 0;
  if (!useAsync) {
    try {
      const res = await client.dryRunFunction(entry.id, payload, branchId);
      printManifestSummary(res.manifest, io);
      return true;
    } catch (err) {
      if (!(err instanceof LodgeApiError && err.status === 409 && /dry-run-jobs/i.test(err.message))) {
        throw err;
      }
      io.out("Function requires package environment; switching to durable dry-run-jobs...");
    }
  }

  const started = await client.startFunctionPreviewJob(entry.id, payload, branchId);
  io.out(`Started preview job ${started.id} for "${entry.name}"...`);
  let current = started;
  const deadline = Date.now() + 180_000;
  while (
    current.status !== "completed" &&
    current.status !== "succeeded" &&
    current.status !== "failed" &&
    current.status !== "cancelled"
  ) {
    if (Date.now() > deadline) {
      io.err(`Preview job ${current.id} timed out after 180s (status=${current.status}).`);
      return false;
    }
    await new Promise((r) => setTimeout(r, 1500));
    current = await client.getFunctionPreviewJob(entry.id, started.id);
  }
  if (current.status === "failed" || current.status === "cancelled") {
    io.err(`Dry-run ${current.status}: ${current.error ?? current.phase}`);
    return false;
  }
  printManifestSummary(current.manifest, io);
  return true;
}

export async function cmdFnPush(
  client: LodgeClient,
  options: {
    cwd: string;
    ref: string;
    branchId?: string | null;
    allowMain?: boolean;
    runTest?: boolean;
    inputsPath?: string;
    settingsPath?: string;
    skipSyntaxCheck?: boolean;
    strict?: boolean;
  },
  io: CliIo
): Promise<boolean> {
  const root = resolve(options.cwd);
  const entry = findTrackedFunction(root, options.ref);
  const activeBranch = options.branchId !== undefined ? options.branchId : (entry.branchId ?? null);

  const check = checkFunctionSource({
    cwd: root,
    entry,
    branchId: activeBranch,
    allowMain: options.allowMain,
    skipSyntaxCheck: options.skipSyntaxCheck,
    strict: options.strict,
  });
  for (const issue of check.issues) {
    io.err(
      `[${issue.severity === "error" ? "ERROR" : "WARN "}] (${issue.rule}) ${issue.path}: ${issue.message}`
    );
  }
  if (!check.ok) {
    io.err("Aborted push: fix function check errors above.");
    return false;
  }

  if (options.runTest) {
    const ok = await cmdFnTest(
      client,
      {
        cwd: root,
        ref: options.ref,
        branchId: activeBranch,
        inputsPath: options.inputsPath,
        settingsPath: options.settingsPath,
        skipSyntaxCheck: true,
      },
      io
    );
    if (!ok) return false;
  }

  const nextHash = sha256Text(check.sourceCode);
  if (nextHash === entry.sourceHash) {
    io.out(`No local source changes to push for "${entry.name}".`);
    return true;
  }

  const updated = await client.updateFunctionSource(entry.id, check.sourceCode, activeBranch);
  const state = loadFunctionsState(root);
  state.functions[entry.localPath] = {
    ...entry,
    id: updated.id,
    branchId: activeBranch,
    sourceHash: nextHash,
    packageRequirements: updated.package_requirements ?? entry.packageRequirements,
    packageRequests: (updated.package_requests ?? []).map((r) => ({
      package_name: r.package_name,
      version_specifier: r.version_specifier ?? null,
      status: r.status,
    })),
  };
  saveFunctionsState(state, root);

  const forkNote = updated.id !== entry.id ? ` (forked branch working copy ${updated.id})` : "";
  io.out(
    `Pushed "${updated.name}" (${entry.localPath}) -> ${activeBranch ? `branch ${activeBranch}` : "Main"}${forkNote}.`
  );
  return true;
}
