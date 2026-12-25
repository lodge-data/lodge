/**
 * Local credentials and workspace state management for @lodge-labs/cli.
 *
 * Credentials live in ~/.config/lodge/credentials.json (0600) or via
 * LODGE_BASE_URL + LODGE_API_KEY environment variables. Never store secrets
 * inside project files (.lodge/config.json or .lodge/app.json).
 */

import { createHash } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";

export interface StoredCredentials {
  baseUrl: string;
  apiKey: string;
}

export interface ProjectConfig {
  baseUrl?: string;
  projectId: string;
  projectName?: string;
  branchId?: string | null;
  branchName?: string | null;
  externalAppId?: string | null;
  typesPath?: string;
}

export interface AppWorkspaceState {
  workspaceId: string;
  workspaceName: string;
  projectId: string;
  branchId?: string | null;
  revision: number;
  directories: string[];
  fileHashes: Record<string, string>;
}

export interface TrackedFunctionEntry {
  id: string;
  name: string;
  projectId: string;
  branchId?: string | null;
  localPath: string;
  sourceHash: string;
  packageRequirements: string[];
  packageRequests: Array<{ package_name: string; version_specifier?: string | null; status: string }>;
}

export interface FunctionsState {
  functions: Record<string, TrackedFunctionEntry>;
}

export function credentialsPath(): string {
  const xdg = process.env.XDG_CONFIG_HOME?.trim();
  const base = xdg && xdg.length > 0 ? xdg : join(homedir(), ".config");
  return join(base, "lodge", "credentials.json");
}

export function normalizeBaseUrl(raw: string): string {
  const trimmed = raw.trim().replace(/\/+$/, "");
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error(`Invalid Lodge base URL: ${raw}`);
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(`Lodge base URL must use http:// or https://: ${raw}`);
  }
  return trimmed;
}

export function loadStoredCredentials(): StoredCredentials | null {
  const path = credentialsPath();
  if (!existsSync(path)) return null;
  const parsed = JSON.parse(readFileSync(path, "utf8")) as Partial<StoredCredentials>;
  if (!parsed.baseUrl || !parsed.apiKey) return null;
  return {
    baseUrl: normalizeBaseUrl(parsed.baseUrl),
    apiKey: parsed.apiKey.trim(),
  };
}

export function saveStoredCredentials(creds: StoredCredentials): string {
  const path = credentialsPath();
  mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
  const normalized: StoredCredentials = {
    baseUrl: normalizeBaseUrl(creds.baseUrl),
    apiKey: creds.apiKey.trim(),
  };
  writeFileSync(path, JSON.stringify(normalized, null, 2) + "\n", {
    encoding: "utf8",
    mode: 0o600,
  });
  try {
    chmodSync(path, 0o600);
  } catch {
    // Non-POSIX filesystems may ignore chmod.
  }
  return path;
}

export function resolveCredentials(overrides?: {
  baseUrl?: string;
  apiKey?: string;
  cwd?: string;
}): StoredCredentials {
  const stored = loadStoredCredentials();
  const projectConfig = loadProjectConfig(overrides?.cwd);
  const baseUrlRaw =
    overrides?.baseUrl ??
    process.env.LODGE_BASE_URL ??
    projectConfig?.baseUrl ??
    stored?.baseUrl;
  const apiKey = (
    overrides?.apiKey ??
    process.env.LODGE_API_KEY ??
    stored?.apiKey ??
    ""
  ).trim();

  if (!baseUrlRaw) {
    throw new Error(
      "No Lodge base URL configured. Run `lodge login --url <url> --api-key <key>` or set LODGE_BASE_URL."
    );
  }
  if (!apiKey) {
    throw new Error(
      "No Lodge API key configured. Run `lodge login --url <url> --api-key <key>` or set LODGE_API_KEY."
    );
  }
  return { baseUrl: normalizeBaseUrl(baseUrlRaw), apiKey };
}

export function lodgeDir(cwd: string = process.cwd()): string {
  return join(resolve(cwd), ".lodge");
}

export function projectConfigPath(cwd: string = process.cwd()): string {
  return join(lodgeDir(cwd), "config.json");
}

export function appStatePath(cwd: string = process.cwd()): string {
  return join(lodgeDir(cwd), "app.json");
}

export function loadProjectConfig(cwd: string = process.cwd()): ProjectConfig | null {
  const path = projectConfigPath(cwd);
  if (!existsSync(path)) return null;
  const parsed = JSON.parse(readFileSync(path, "utf8")) as Partial<ProjectConfig>;
  if (!parsed.projectId) return null;
  return parsed as ProjectConfig;
}

export function saveProjectConfig(config: ProjectConfig, cwd: string = process.cwd()): string {
  const path = projectConfigPath(cwd);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, JSON.stringify(config, null, 2) + "\n", "utf8");
  return path;
}

export function loadAppState(cwd: string = process.cwd()): AppWorkspaceState | null {
  const path = appStatePath(cwd);
  if (!existsSync(path)) return null;
  const parsed = JSON.parse(readFileSync(path, "utf8")) as Partial<AppWorkspaceState>;
  if (!parsed.workspaceId || !parsed.projectId) return null;
  return {
    workspaceId: parsed.workspaceId,
    workspaceName: parsed.workspaceName ?? parsed.workspaceId,
    projectId: parsed.projectId,
    branchId: parsed.branchId ?? null,
    revision: parsed.revision ?? 1,
    directories: parsed.directories ?? [],
    fileHashes: parsed.fileHashes ?? {},
  };
}

export function saveAppState(state: AppWorkspaceState, cwd: string = process.cwd()): string {
  const path = appStatePath(cwd);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, JSON.stringify(state, null, 2) + "\n", "utf8");
  return path;
}

export function functionsStatePath(cwd: string = process.cwd()): string {
  return join(lodgeDir(cwd), "functions.json");
}

export function loadFunctionsState(cwd: string = process.cwd()): FunctionsState {
  const path = functionsStatePath(cwd);
  if (!existsSync(path)) return { functions: {} };
  const parsed = JSON.parse(readFileSync(path, "utf8")) as Partial<FunctionsState>;
  return { functions: parsed.functions ?? {} };
}

export function saveFunctionsState(state: FunctionsState, cwd: string = process.cwd()): string {
  const path = functionsStatePath(cwd);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, JSON.stringify(state, null, 2) + "\n", "utf8");
  return path;
}

export function sha256Text(content: string): string {
  return createHash("sha256").update(content, "utf8").digest("hex");
}
