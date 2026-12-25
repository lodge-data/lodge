/**
 * Branch management & project status commands.
 *
 * Includes real-world readiness warnings grounded in customer agent runs:
 *   - generic unnamed "Ontology Operation" drafts
 *   - unstaged branch changes
 *   - newly added operation types with zero verified runs
 */

import { resolve } from "node:path";

import type { BranchChangeRead, LodgeClient } from "./client.js";
import { loadAppState, loadProjectConfig, saveProjectConfig } from "./config.js";
import type { CliIo } from "./app_commands.js";

const GENERIC_OP_NAMES = new Set(["ontology operation", "untitled operation", "new operation"]);

export interface BranchAuditSummary {
  totalChanges: number;
  unstagedCount: number;
  unnamedOperations: BranchChangeRead[];
  createdOperationNames: string[];
  untestedOperations: string[];
}

export function auditBranchChanges(
  changes: BranchChangeRead[],
  executedOpNames: Set<string>
): BranchAuditSummary {
  const unstagedCount = changes.filter((c) => c.staged === false).length;
  const unnamedOperations = changes.filter(
    (c) =>
      c.resource_kind === "ontology_operation" &&
      GENERIC_OP_NAMES.has((c.display_name ?? "").trim().toLowerCase())
  );
  const createdOperationNames = changes
    .filter(
      (c) =>
        c.resource_kind === "ontology_operation" &&
        c.change_type === "created" &&
        (c.display_name ?? "").trim().length > 0 &&
        !GENERIC_OP_NAMES.has((c.display_name ?? "").trim().toLowerCase())
    )
    .map((c) => (c.display_name ?? "").trim());
  const untestedOperations = createdOperationNames.filter(
    (name) => !executedOpNames.has(name.toLowerCase())
  );
  return {
    totalChanges: changes.length,
    unstagedCount,
    unnamedOperations,
    createdOperationNames,
    untestedOperations,
  };
}

export async function cmdBranchList(
  client: LodgeClient,
  projectId: string,
  activeBranchId: string | null | undefined,
  io: CliIo
): Promise<void> {
  const branches = await client.listBranches(projectId);
  if (branches.length === 0) {
    io.out("No active branches found. Create one with `lodge branch create <name>`.");
    return;
  }
  for (const b of branches) {
    const marker = activeBranchId === b.id ? "*" : " ";
    io.out(`${marker} ${b.id}  [${b.status}]  ${b.name}`);
  }
}

export async function cmdBranchCreate(
  client: LodgeClient,
  cwd: string,
  projectId: string,
  name: string,
  description: string | undefined,
  io: CliIo
): Promise<void> {
  const branch = await client.createBranch(projectId, name, description);
  const root = resolve(cwd);
  const existing = loadProjectConfig(root) ?? { projectId, baseUrl: client.baseUrl };
  saveProjectConfig(
    {
      ...existing,
      projectId,
      branchId: branch.id,
      branchName: branch.name,
    },
    root
  );
  io.out(`Created and selected branch "${branch.name}" (${branch.id}).`);
}

export async function cmdBranchUse(
  client: LodgeClient,
  cwd: string,
  projectId: string,
  ref: string,
  io: CliIo
): Promise<void> {
  const root = resolve(cwd);
  const existing = loadProjectConfig(root) ?? { projectId, baseUrl: client.baseUrl };
  if (ref.toLowerCase() === "main") {
    saveProjectConfig({ ...existing, projectId, branchId: null, branchName: null }, root);
    io.out("Switched active context to Main. (Note: `lodge app push` requires `--allow-main` on Main.)");
    return;
  }
  const branches = await client.listBranches(projectId);
  const match = branches.find(
    (b) => b.id === ref || b.name.toLowerCase() === ref.toLowerCase()
  );
  if (!match) {
    throw new Error(`Branch "${ref}" not found in project ${projectId}.`);
  }
  saveProjectConfig(
    { ...existing, projectId, branchId: match.id, branchName: match.name },
    root
  );
  io.out(`Switched active branch to "${match.name}" (${match.id}).`);
}

export async function cmdBranchDiff(
  client: LodgeClient,
  projectId: string,
  branchId: string | null | undefined,
  io: CliIo
): Promise<void> {
  if (!branchId) {
    io.out("Active context is Main (no branch selected). Run `lodge branch use <name>` to inspect a branch.");
    return;
  }
  const changes = await client.listBranchChanges(branchId);
  if (changes.length === 0) {
    io.out(`Branch ${branchId} has 0 pending changes.`);
    return;
  }

  const byKind = new Map<string, number>();
  for (const c of changes) {
    const key = `${c.resource_kind} (${c.change_type})`;
    byKind.set(key, (byKind.get(key) ?? 0) + 1);
  }
  io.out(`Branch ${branchId}: ${changes.length} change(s)`);
  for (const [k, cnt] of [...byKind.entries()].sort((a, b) => b[1] - a[1])) {
    io.out(`  ${String(cnt).padStart(4)}  ${k}`);
  }

  const executedOpNames = new Set<string>();
  try {
    const runs = await client.listOperationRuns(projectId, branchId);
    for (const r of runs) {
      if (r.operation_type_name) executedOpNames.add(r.operation_type_name.toLowerCase());
    }
  } catch {
    // Scope may not include operation runs; skip run check gracefully.
  }

  const audit = auditBranchChanges(changes, executedOpNames);
  if (audit.unnamedOperations.length > 0) {
    io.err(
      `\nWARN: Found ${audit.unnamedOperations.length} generic "Ontology Operation" branch entry/entries. Confirm these are verified branch runs rather than unnamed draft operation definitions before merging.`
    );
  }
  if (audit.unstagedCount > 0) {
    io.err(
      `WARN: ${audit.unstagedCount}/${audit.totalChanges} branch change(s) are unstaged. Stage and review changes before merging to Main.`
    );
  }
  if (audit.untestedOperations.length > 0) {
    const sample = audit.untestedOperations.slice(0, 6).join(", ");
    const more =
      audit.untestedOperations.length > 6
        ? `, and ${audit.untestedOperations.length - 6} more`
        : "";
    io.err(
      `WARN: ${audit.untestedOperations.length} new operation(s) have no verified run on this branch yet: ${sample}${more}. Test each governed decision once on the branch before merging.`
    );
  }
}

export async function cmdStatus(
  client: LodgeClient,
  cwd: string,
  io: CliIo
): Promise<void> {
  const root = resolve(cwd);
  const config = loadProjectConfig(root);
  const appState = loadAppState(root);
  const me = await client.getMe();

  io.out(`User:     ${me.email}${me.display_name ? ` (${me.display_name})` : ""}`);
  io.out(`Server:   ${client.baseUrl}`);
  io.out(`Scopes:   ${me.granted_scopes?.length ? me.granted_scopes.join(", ") : "(session/default)"}`);

  if (!config) {
    io.out("Project:  (not linked — run `lodge init --project <id>` or `lodge app pull <workspace>`)");
    return;
  }
  io.out(`Project:  ${config.projectName ? `${config.projectName} (${config.projectId})` : config.projectId}`);
  io.out(`Branch:   ${config.branchName ? `${config.branchName} (${config.branchId})` : config.branchId ?? "Main"}`);
  if (appState) {
    io.out(`App:      ${appState.workspaceName} (${appState.workspaceId}, local rev ${appState.revision})`);
  }

  try {
    const setup = await client.getProjectSetup(config.projectId);
    if (typeof setup.goal === "string" && setup.goal.trim()) {
      io.out(`Goal:     ${setup.goal.trim()}`);
    }
  } catch {
    // Optional
  }

  if (config.branchId) {
    io.out("");
    await cmdBranchDiff(client, config.projectId, config.branchId, io);
  }
}
