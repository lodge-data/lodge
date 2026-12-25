/**
 * Auth, project onboarding, type generation, and canonical instructions commands.
 */

import { join, resolve } from "node:path";

import { fetchAgentGuideSections, writeAgentGuideFiles } from "./agent_guide.js";
import type { CliIo } from "./app_commands.js";
import { LodgeClient } from "./client.js";
import { loadProjectConfig, saveProjectConfig, saveStoredCredentials } from "./config.js";
import {
  generatePythonTypes,
  generateTypeScriptTypes,
  writeGeneratedTypesFile,
} from "./types_gen.js";

export async function cmdLogin(
  baseUrl: string,
  apiKey: string,
  io: CliIo
): Promise<void> {
  const client = new LodgeClient(baseUrl, apiKey);
  const me = await client.getMe();
  const savedTo = saveStoredCredentials({ baseUrl: client.baseUrl, apiKey });
  io.out(`Authenticated as ${me.email} against ${client.baseUrl}`);
  if (me.granted_scopes && me.granted_scopes.length > 0) {
    io.out(`Granted scopes: ${me.granted_scopes.join(", ")}`);
  }
  if (me.granted_project_ids && me.granted_project_ids.length > 0) {
    io.out(`Granted projects: ${me.granted_project_ids.join(", ")}`);
  }
  io.out(`Saved credentials to ${savedTo} (mode 0600).`);
}

export async function cmdWhoami(client: LodgeClient, io: CliIo): Promise<void> {
  const me = await client.getMe();
  io.out(`${me.email} (${client.baseUrl})`);
  if (me.granted_scopes) {
    io.out(`Scopes: ${me.granted_scopes.join(", ") || "none"}`);
  }
  const projects = await client.listMyProjects().catch(() => []);
  if (projects.length > 0) {
    io.out(`Accessible projects (${projects.length}):`);
    for (const p of projects.slice(0, 20)) {
      io.out(`  ${p.id}  ${p.name}`);
    }
  }
}

export async function cmdTypes(
  client: LodgeClient,
  options: {
    cwd: string;
    projectId: string;
    branchId?: string | null;
    branchName?: string | null;
    lang?: "ts" | "python";
    outPath?: string;
  },
  io: CliIo
): Promise<string> {
  const lang = options.lang ?? "ts";
  const [ontology, operations] = await Promise.all([
    client.getEffectiveOntology(options.projectId, options.branchId),
    client.listOperationTypes(options.projectId, options.branchId),
  ]);
  const defaultRel = lang === "python" ? "lodge_types.py" : "src/lodge.generated.ts";
  const outPath = resolve(options.cwd, options.outPath ?? defaultRel);
  const content =
    lang === "python"
      ? generatePythonTypes(ontology, operations, {
          branchId: options.branchId,
          branchName: options.branchName,
        })
      : generateTypeScriptTypes(ontology, operations, {
          branchId: options.branchId,
          branchName: options.branchName,
        });
  writeGeneratedTypesFile(outPath, content);
  io.out(
    `Wrote ${outPath} (${ontology.entity_types.length} entity types, ${ontology.relationship_types.length} relationship types, ${operations.length} operation types)`
  );
  return outPath;
}

export async function cmdInstructions(
  client: LodgeClient,
  options: {
    cwd: string;
    topic?: string;
    sync?: boolean;
    projectId?: string;
    branchId?: string | null;
    branchName?: string | null;
  },
  io: CliIo
): Promise<void> {
  if (options.sync) {
    const config = loadProjectConfig(options.cwd);
    const projectId = options.projectId ?? config?.projectId;
    if (!projectId) {
      throw new Error("Pass `--project <id>` or run `lodge init` before `--sync`.");
    }
    let setupGoal: string | null = null;
    try {
      const setup = await client.getProjectSetup(projectId);
      setupGoal = typeof setup.goal === "string" ? setup.goal : null;
    } catch {
      // Optional
    }
    const sections = await fetchAgentGuideSections(client);
    const { guidePath, updatedFiles } = writeAgentGuideFiles(resolve(options.cwd), {
      projectId,
      projectName: config?.projectName,
      branchId: options.branchId ?? config?.branchId ?? null,
      branchName: options.branchName ?? config?.branchName ?? null,
      typesRelativePath: config?.typesPath ?? "src/lodge.generated.ts",
      setupGoal,
      topicSections: sections,
    });
    io.out(`Synced canonical Lodge agent instructions -> ${guidePath}`);
    io.out(`Updated: ${updatedFiles.join(", ")}`);
    return;
  }

  const res = await client.getAgentInstructions(options.topic);
  io.out(res.markdown);
}

export async function cmdInit(
  client: LodgeClient,
  options: {
    cwd: string;
    projectId?: string;
    branchId?: string | null;
    registerExternalApp?: string;
    lang?: "ts" | "python";
    typesOut?: string;
  },
  io: CliIo
): Promise<void> {
  const root = resolve(options.cwd);
  let projectId = options.projectId;
  let projectName: string | undefined;

  const projects = await client.listMyProjects();
  if (!projectId) {
    if (projects.length === 1 && projects[0]) {
      projectId = projects[0].id;
      projectName = projects[0].name;
    } else {
      const list = projects.map((p) => `  ${p.id}  ${p.name}`).join("\n");
      throw new Error(
        `Multiple projects available; pass \`--project <id>\`:\n${list || "  (none)"}`
      );
    }
  } else {
    projectName = projects.find((p) => p.id === projectId)?.name;
  }

  let branchName: string | null = null;
  if (options.branchId) {
    const branches = await client.listBranches(projectId).catch(() => []);
    branchName = branches.find((b) => b.id === options.branchId)?.name ?? null;
  }

  let externalAppId: string | null = null;
  if (options.registerExternalApp) {
    const created = await client.createExternalApp(projectId, options.registerExternalApp);
    externalAppId = created.app_id ?? created.id;
    io.out(`Registered external app "${created.name}" -> ${externalAppId}`);
  }

  const typesRel =
    options.typesOut ?? (options.lang === "python" ? "lodge_types.py" : "src/lodge.generated.ts");

  saveProjectConfig(
    {
      baseUrl: client.baseUrl,
      projectId,
      projectName,
      branchId: options.branchId ?? null,
      branchName,
      externalAppId,
      typesPath: typesRel,
    },
    root
  );

  await cmdTypes(
    client,
    {
      cwd: root,
      projectId,
      branchId: options.branchId ?? null,
      branchName,
      lang: options.lang ?? "ts",
      outPath: join(root, typesRel),
    },
    io
  );

  let setupGoal: string | null = null;
  try {
    const setup = await client.getProjectSetup(projectId);
    setupGoal = typeof setup.goal === "string" ? setup.goal : null;
  } catch {
    // Optional
  }
  const sections = await fetchAgentGuideSections(client);
  const { guidePath } = writeAgentGuideFiles(root, {
    projectId,
    projectName,
    branchId: options.branchId ?? null,
    branchName,
    typesRelativePath: typesRel,
    setupGoal,
    topicSections: sections,
  });

  io.out(`Initialized Lodge workspace in ${root}`);
  io.out(`Agent best-practices guide: ${guidePath} (linked from AGENTS.md & CLAUDE.md)`);
}
