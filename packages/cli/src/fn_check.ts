/**
 * Local static & policy checks for Python ontology functions (`lodge fn check`).
 *
 * Enforces Lodge's transform-only function policy locally before dry-run/push:
 *   - no API keys or private keys in function source
 *   - no forbidden side-effect / network / subprocess imports
 *   - no dynamic eval / exec / os.system calls
 *   - package approval status checks from .lodge/functions.json
 *   - local `python3 -m py_compile` syntax verification
 *   - review-branch guard (refuses Main push unless --allow-main)
 */

import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";

import type { TrackedFunctionEntry } from "./config.js";

export interface FunctionCheckIssue {
  severity: "error" | "warning";
  rule: string;
  path: string;
  message: string;
}

const SECRET_PATTERNS: Array<{ name: string; re: RegExp }> = [
  { name: "lodge_api_key", re: /\bexk_[0-9a-fA-F]{16,}\b/ },
  { name: "private_key", re: /-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/ },
  { name: "bearer_secret", re: /Authorization["']?\s*[:=]\s*["']Bearer\s+[A-Za-z0-9._-]{20,}/ },
];

const FORBIDDEN_PY_IMPORTS = new Set([
  "subprocess",
  "socket",
  "http",
  "urllib",
  "requests",
  "httpx",
  "aiohttp",
  "shutil",
  "ctypes",
  "multiprocessing",
  "ftplib",
  "smtplib",
  "telnetlib",
  "webbrowser",
]);

const PY_IMPORT_RE = /^\s*(?:import\s+([a-zA-Z0-9_.,\s]+)|from\s+([a-zA-Z0-9_.]+)\s+import\b)/gm;
const DANGEROUS_CALL_RE = /\b(?:os\.system|os\.popen|eval|exec|__import__)\s*\(/;

export function checkFunctionSource(options: {
  cwd: string;
  entry: TrackedFunctionEntry;
  branchId?: string | null;
  allowMain?: boolean;
  skipSyntaxCheck?: boolean;
  strict?: boolean;
}): { ok: boolean; issues: FunctionCheckIssue[]; sourceCode: string } {
  const root = resolve(options.cwd);
  const fullPath = join(root, options.entry.localPath);
  if (!existsSync(fullPath)) {
    throw new Error(`Local function file not found: ${fullPath}`);
  }
  const sourceCode = readFileSync(fullPath, "utf8");
  const issues: FunctionCheckIssue[] = [];

  if (!options.branchId && !options.allowMain) {
    issues.push({
      severity: "error",
      rule: "branch_required",
      path: ".lodge/config.json",
      message:
        "Active branch is Main. Select a review branch (`lodge branch create <name>` or `lodge branch use <id>`) before pushing, or pass `--allow-main`.",
    });
  }

  for (const pat of SECRET_PATTERNS) {
    if (pat.re.test(sourceCode)) {
      issues.push({
        severity: "error",
        rule: "secret_detected",
        path: options.entry.localPath,
        message: `Potential credential (${pat.name}) detected in Python function source.`,
      });
    }
  }

  PY_IMPORT_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = PY_IMPORT_RE.exec(sourceCode)) !== null) {
    const roots: string[] = [];
    if (match[1]) {
      for (const part of match[1].split(",")) {
        const mod = part.trim().split(/\s+/)[0]?.split(".")[0];
        if (mod) roots.push(mod);
      }
    } else if (match[2]) {
      const mod = match[2].split(".")[0];
      if (mod) roots.push(mod);
    }
    for (const rootMod of roots) {
      if (FORBIDDEN_PY_IMPORTS.has(rootMod)) {
        issues.push({
          severity: "error",
          rule: "forbidden_side_effect_import",
          path: options.entry.localPath,
          message: `Import "${rootMod}" violates Lodge's transform-only function policy (no outbound network or OS subprocess calls).`,
        });
      }
    }
  }

  if (DANGEROUS_CALL_RE.test(sourceCode)) {
    issues.push({
      severity: "error",
      rule: "forbidden_dynamic_exec",
      path: options.entry.localPath,
      message:
        "Dynamic execution (`eval`, `exec`, `__import__`, `os.system`, `os.popen`) is disallowed in Lodge functions.",
    });
  }

  for (const req of options.entry.packageRequests ?? []) {
    if (req.status === "denied") {
      issues.push({
        severity: "error",
        rule: "package_denied",
        path: options.entry.localPath,
        message: `Package "${req.package_name}" was denied by a project administrator.`,
      });
    } else if (req.status === "requested") {
      issues.push({
        severity: "warning",
        rule: "package_pending_approval",
        path: options.entry.localPath,
        message: `Package "${req.package_name}" is still awaiting project package approval before dry-run/execution.`,
      });
    }
  }

  if (!options.skipSyntaxCheck) {
    const res = spawnSync("python3", ["-m", "py_compile", fullPath], {
      cwd: root,
      encoding: "utf8",
      timeout: 15_000,
    });
    if (res.error && (res.error as NodeJS.ErrnoException).code === "ENOENT") {
      issues.push({
        severity: "warning",
        rule: "python_unavailable",
        path: options.entry.localPath,
        message: "`python3` not found on PATH; skipped local syntax check.",
      });
    } else if (res.status !== 0) {
      const detail = `${res.stderr ?? ""}\n${res.stdout ?? ""}`.trim();
      issues.push({
        severity: "error",
        rule: "python_syntax_error",
        path: options.entry.localPath,
        message: `Python syntax check failed:\n${detail}`,
      });
    }
  }

  const hasFail = issues.some(
    (i) => i.severity === "error" || (options.strict && i.severity === "warning")
  );
  return { ok: !hasFail, issues, sourceCode };
}
