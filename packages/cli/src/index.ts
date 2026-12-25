/**
 * @lodge-labs/cli command router and argument parser.
 */

import {
  cmdAppCheck,
  cmdAppDev,
  cmdAppList,
  cmdAppPublish,
  cmdAppPush,
  cmdAppPull,
  type CliIo,
} from "./app_commands.js";
import {
  cmdBranchCreate,
  cmdBranchDiff,
  cmdBranchList,
  cmdBranchUse,
  cmdStatus,
} from "./branch_commands.js";
import {
  cmdFnCheck,
  cmdFnList,
  cmdFnPull,
  cmdFnPush,
  cmdFnTest,
} from "./fn_commands.js";
import { LodgeClient } from "./client.js";
import { loadAppState, loadProjectConfig, resolveCredentials } from "./config.js";
import {
  cmdInit,
  cmdInstructions,
  cmdLogin,
  cmdTypes,
  cmdWhoami,
} from "./init_command.js";

export interface ParsedArgs {
  positionals: string[];
  flags: Record<string, string | boolean>;
}

const VALUE_FLAGS = new Set([
  "url",
  "api-key",
  "project",
  "branch",
  "out",
  "lang",
  "access",
  "port",
  "description",
  "register-external-app",
  "cwd",
  "inputs",
  "settings",
]);

export function parseArgs(argv: string[]): ParsedArgs {
  const positionals: string[] = [];
  const flags: Record<string, string | boolean> = {};
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i] ?? "";
    if (!arg.startsWith("--")) {
      if (arg === "-h") {
        flags.help = true;
      } else {
        positionals.push(arg);
      }
      continue;
    }
    const stripped = arg.slice(2);
    const eqIdx = stripped.indexOf("=");
    if (eqIdx >= 0) {
      flags[stripped.slice(0, eqIdx)] = stripped.slice(eqIdx + 1);
      continue;
    }
    if (VALUE_FLAGS.has(stripped)) {
      const next = argv[i + 1];
      if (next === undefined || next.startsWith("--")) {
        throw new Error(`Flag --${stripped} requires a value.`);
      }
      flags[stripped] = next;
      i += 1;
    } else {
      flags[stripped] = true;
    }
  }
  return { positionals, flags };
}

function stringFlag(flags: Record<string, string | boolean>, name: string): string | undefined {
  const v = flags[name];
  return typeof v === "string" ? v : undefined;
}

function boolFlag(flags: Record<string, string | boolean>, name: string): boolean {
  return flags[name] === true;
}

const HELP_TEXT = `Usage: lodge <command> [options]

Developer & coding-agent CLI for Lodge (@lodge-labs/cli)

Commands:
  login --url <url> --api-key <key>      Authenticate and store credentials (0600)
  whoami                                 Show authenticated user, scopes, and projects
  status                                 Show linked project, branch, setup goal, and branch warnings
  init [--project <id>] [--branch <id>]  Link repo, generate types, and install AGENTS.md guidance
  instructions [topic] [--sync]          Print canonical Lodge instructions or sync .lodge/AGENT_GUIDE.md
  types [--lang ts|python] [--out path]  Generate strict ontology & operation types

  branch list                            List active project branches
  branch create <name>                   Create and select a review branch
  branch use <id|name|main>              Switch active branch context
  branch diff                            Summarize branch changes and readiness warnings

  app list                               List project App Workspaces
  app pull <id|name>                     Pull App Workspace files, types, and agent guide locally
  app dev [--port 4179] [--vite]         Start localhost-only authenticated dev proxy (and optional Vite)
  app check [--strict] [--allow-main]    Run local guardrails (secrets, deps, styling, tsc, branch safety)
  app push [--verify-build] [--strict]   Validate, push changed files, report server source_findings
  app publish --access <mode>            Build and publish (organization|signed_in|guest_link|link)

  fn list                                List Python ontology functions in the project
  fn pull [id|name]                      Pull Python function(s) into functions/*.py + lodge_types.py
  fn check [file|name]                   Check syntax, secrets, transform-only imports, package status
  fn test <file|name> [--inputs f.json]  Run Lodge remote dry-run / dry-run-jobs on local source
  fn push <file|name> [--test]           Validate and push Python function source to active branch

Global options:
  --url <url>       Override LODGE_BASE_URL
  --api-key <key>   Override LODGE_API_KEY
  --project <id>    Override linked project ID
  --branch <id>     Override active Lodge branch ID
  --cwd <dir>       Working directory (default: current directory)
  -h, --help        Show this help
`;

export async function runCli(
  argv: string[],
  io: CliIo = {
    out: (line) => process.stdout.write(`${line}\n`),
    err: (line) => process.stderr.write(`${line}\n`),
  }
): Promise<number> {
  try {
    const { positionals, flags } = parseArgs(argv);
    const cmd = positionals[0];
    if (!cmd || boolFlag(flags, "help")) {
      io.out(HELP_TEXT.trimEnd());
      return 0;
    }

    const cwd = stringFlag(flags, "cwd") ?? process.cwd();
    const baseUrlOverride = stringFlag(flags, "url");
    const apiKeyOverride = stringFlag(flags, "api-key");

    if (cmd === "login") {
      const url = baseUrlOverride ?? process.env.LODGE_BASE_URL;
      const key = apiKeyOverride ?? process.env.LODGE_API_KEY;
      if (!url || !key) {
        throw new Error("Usage: lodge login --url <https://...> --api-key <exk_...>");
      }
      await cmdLogin(url, key, io);
      return 0;
    }

    const config = loadProjectConfig(cwd);
    const appState = loadAppState(cwd);
    const resolvedProjectId = stringFlag(flags, "project") ?? config?.projectId ?? appState?.projectId;
    const resolvedBranchId =
      stringFlag(flags, "branch") !== undefined
        ? stringFlag(flags, "branch")!
        : (config?.branchId ?? appState?.branchId ?? null);

    // `app check` and `fn check` can run offline without credentials
    if (cmd === "app" && positionals[1] === "check") {
      const ok = cmdAppCheck(
        {
          cwd,
          branchId: resolvedBranchId,
          allowMain: boolFlag(flags, "allow-main"),
          allowCustomStyling: boolFlag(flags, "allow-custom-styling"),
          skipTypecheck: boolFlag(flags, "skip-typecheck"),
          strict: boolFlag(flags, "strict"),
        },
        io
      );
      return ok ? 0 : 1;
    }
    if (cmd === "fn" && positionals[1] === "check") {
      const ok = cmdFnCheck(
        {
          cwd,
          ref: positionals[2],
          branchId: resolvedBranchId,
          allowMain: boolFlag(flags, "allow-main"),
          skipSyntaxCheck: boolFlag(flags, "skip-syntax-check"),
          strict: boolFlag(flags, "strict"),
        },
        io
      );
      return ok ? 0 : 1;
    }

    const creds = resolveCredentials({ baseUrl: baseUrlOverride, apiKey: apiKeyOverride, cwd });
    const client = new LodgeClient(creds.baseUrl, creds.apiKey);

    switch (cmd) {
      case "whoami":
        await cmdWhoami(client, io);
        return 0;

      case "status":
        await cmdStatus(client, cwd, io);
        return 0;

      case "init": {
        const langRaw = stringFlag(flags, "lang");
        const lang = langRaw === "python" ? "python" : "ts";
        await cmdInit(
          client,
          {
            cwd,
            projectId: resolvedProjectId,
            branchId: resolvedBranchId,
            registerExternalApp: stringFlag(flags, "register-external-app"),
            lang,
            typesOut: stringFlag(flags, "out"),
          },
          io
        );
        return 0;
      }

      case "instructions":
        await cmdInstructions(
          client,
          {
            cwd,
            topic: positionals[1],
            sync: boolFlag(flags, "sync"),
            projectId: resolvedProjectId,
            branchId: resolvedBranchId,
            branchName: config?.branchName ?? null,
          },
          io
        );
        return 0;

      case "types": {
        if (!resolvedProjectId) {
          throw new Error("No project linked. Pass `--project <id>` or run `lodge init`.");
        }
        const langRaw = stringFlag(flags, "lang");
        const lang = langRaw === "python" ? "python" : "ts";
        await cmdTypes(
          client,
          {
            cwd,
            projectId: resolvedProjectId,
            branchId: resolvedBranchId,
            branchName: config?.branchName ?? null,
            lang,
            outPath: stringFlag(flags, "out"),
          },
          io
        );
        return 0;
      }

      case "branch": {
        if (!resolvedProjectId) {
          throw new Error("No project linked. Pass `--project <id>` or run `lodge init`.");
        }
        const sub = positionals[1];
        if (sub === "list") {
          await cmdBranchList(client, resolvedProjectId, resolvedBranchId, io);
          return 0;
        }
        if (sub === "create") {
          const name = positionals[2];
          if (!name) throw new Error("Usage: lodge branch create <name>");
          await cmdBranchCreate(
            client,
            cwd,
            resolvedProjectId,
            name,
            stringFlag(flags, "description"),
            io
          );
          return 0;
        }
        if (sub === "use") {
          const ref = positionals[2];
          if (!ref) throw new Error("Usage: lodge branch use <branch-id|name|main>");
          await cmdBranchUse(client, cwd, resolvedProjectId, ref, io);
          return 0;
        }
        if (sub === "diff") {
          await cmdBranchDiff(client, resolvedProjectId, resolvedBranchId, io);
          return 0;
        }
        throw new Error(`Unknown branch subcommand "${sub ?? ""}". Use: list, create, use, diff.`);
      }

      case "app": {
        const sub = positionals[1];
        if (sub === "list") {
          if (!resolvedProjectId) {
            throw new Error("No project linked. Pass `--project <id>` or run `lodge init`.");
          }
          await cmdAppList(client, resolvedProjectId, resolvedBranchId, io);
          return 0;
        }
        if (sub === "pull") {
          const ref = positionals[2];
          if (!ref) throw new Error("Usage: lodge app pull <workspace-id|name> [--project <id>]");
          if (!resolvedProjectId) {
            throw new Error("No project linked. Pass `--project <id>` or run `lodge init`.");
          }
          await cmdAppPull(
            client,
            {
              cwd,
              projectId: resolvedProjectId,
              workspaceRef: ref,
              branchId: resolvedBranchId,
              branchName: config?.branchName ?? null,
              skipTypes: boolFlag(flags, "skip-types"),
              skipGuide: boolFlag(flags, "skip-guide"),
            },
            io
          );
          return 0;
        }
        if (sub === "push") {
          const ok = await cmdAppPush(
            client,
            {
              cwd,
              branchId: resolvedBranchId,
              allowMain: boolFlag(flags, "allow-main"),
              allowCustomStyling: boolFlag(flags, "allow-custom-styling"),
              skipCheck: boolFlag(flags, "skip-check"),
              skipTypecheck: boolFlag(flags, "skip-typecheck"),
              strict: boolFlag(flags, "strict"),
              verifyBuild: boolFlag(flags, "verify-build"),
            },
            io
          );
          return ok ? 0 : 1;
        }
        if (sub === "publish") {
          const access = stringFlag(flags, "access");
          if (!access) {
            throw new Error(
              "Pass explicit `--access organization|signed_in|guest_link|link` when publishing."
            );
          }
          const ok = await cmdAppPublish(
            client,
            {
              cwd,
              accessMode: access,
              confirmPublic: boolFlag(flags, "confirm-public"),
            },
            io
          );
          return ok ? 0 : 1;
        }
        if (sub === "dev") {
          const portStr = stringFlag(flags, "port");
          const port = portStr ? Number.parseInt(portStr, 10) : 4179;
          await cmdAppDev(
            {
              cwd,
              baseUrl: creds.baseUrl,
              apiKey: creds.apiKey,
              branchId: resolvedBranchId,
              port: Number.isFinite(port) ? port : 4179,
              spawnVite: boolFlag(flags, "vite"),
            },
            io
          );
          return 0;
        }
        throw new Error(
          `Unknown app subcommand "${sub ?? ""}". Use: list, pull, dev, check, push, publish.`
        );
      }

      case "fn": {
        const sub = positionals[1];
        if (sub === "list") {
          if (!resolvedProjectId) {
            throw new Error("No project linked. Pass `--project <id>` or run `lodge init`.");
          }
          await cmdFnList(client, resolvedProjectId, resolvedBranchId, io);
          return 0;
        }
        if (sub === "pull") {
          if (!resolvedProjectId) {
            throw new Error("No project linked. Pass `--project <id>` or run `lodge init`.");
          }
          await cmdFnPull(
            client,
            {
              cwd,
              projectId: resolvedProjectId,
              ref: positionals[2],
              branchId: resolvedBranchId,
              branchName: config?.branchName ?? null,
              skipTypes: boolFlag(flags, "skip-types"),
              skipGuide: boolFlag(flags, "skip-guide"),
            },
            io
          );
          return 0;
        }
        if (sub === "test") {
          const ref = positionals[2];
          if (!ref) throw new Error("Usage: lodge fn test <file|name> [--inputs f.json] [--settings f.json]");
          const ok = await cmdFnTest(
            client,
            {
              cwd,
              ref,
              branchId: resolvedBranchId,
              inputsPath: stringFlag(flags, "inputs"),
              settingsPath: stringFlag(flags, "settings"),
              forceAsync: boolFlag(flags, "async"),
              skipSyntaxCheck: boolFlag(flags, "skip-syntax-check"),
            },
            io
          );
          return ok ? 0 : 1;
        }
        if (sub === "push") {
          const ref = positionals[2];
          if (!ref) throw new Error("Usage: lodge fn push <file|name> [--test]");
          const ok = await cmdFnPush(
            client,
            {
              cwd,
              ref,
              branchId: resolvedBranchId,
              allowMain: boolFlag(flags, "allow-main"),
              runTest: boolFlag(flags, "test"),
              inputsPath: stringFlag(flags, "inputs"),
              settingsPath: stringFlag(flags, "settings"),
              skipSyntaxCheck: boolFlag(flags, "skip-syntax-check"),
              strict: boolFlag(flags, "strict"),
            },
            io
          );
          return ok ? 0 : 1;
        }
        throw new Error(
          `Unknown fn subcommand "${sub ?? ""}". Use: list, pull, check, test, push.`
        );
      }

      default:
        throw new Error(`Unknown command "${cmd}". Run \`lodge --help\` for usage.`);
    }
  } catch (err) {
    io.err(`Error: ${err instanceof Error ? err.message : String(err)}`);
    return 1;
  }
}

export * from "./agent_guide.js";
export * from "./app_check.js";
export * from "./app_dev.js";
export * from "./branch_commands.js";
export * from "./client.js";
export * from "./config.js";
export * from "./fn_commands.js";
export * from "./types_gen.js";
