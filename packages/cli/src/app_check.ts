/**
 * Mechanical pre-push guardrails for Lodge App Workspaces (`lodge app check`).
 *
 * Catches issues the server cannot run locally (tsc against generated ontology
 * types, credential leaks before upload, branch-vs-Main safety) and surfaces
 * real-world anti-patterns observed in customer agent runs (heavy custom CSS,
 * raw colors/fonts, unpinned deps, Node-only imports).
 */

import { spawnSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

export type CheckSeverity = "error" | "warning";

export interface CheckIssue {
  severity: CheckSeverity;
  rule: string;
  path: string;
  message: string;
}

export interface AppCheckOptions {
  cwd: string;
  branchId?: string | null;
  allowMain?: boolean;
  allowCustomStyling?: boolean;
  skipTypecheck?: boolean;
  strict?: boolean;
}

export interface AppCheckResult {
  ok: boolean;
  issues: CheckIssue[];
  fileCount: number;
  cssLines: number;
}

const EXACT_SEMVER = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/;
const VIRTUAL_OR_BUILTIN_DEPS = new Set([
  "@lodge/sdk",
  "@lodge/network",
  "tailwindcss",
  "@tailwindcss/vite",
  "@tailwindcss/postcss",
]);
const NODE_ONLY_MODULES = new Set([
  "fs",
  "path",
  "os",
  "child_process",
  "cluster",
  "crypto",
  "dgram",
  "dns",
  "http",
  "http2",
  "https",
  "inspector",
  "net",
  "perf_hooks",
  "readline",
  "repl",
  "stream",
  "tls",
  "tty",
  "v8",
  "vm",
  "worker_threads",
  "zlib",
]);

const SECRET_PATTERNS: Array<{ name: string; re: RegExp }> = [
  { name: "lodge_api_key", re: /\bexk_[0-9a-fA-F]{16,}\b/ },
  { name: "private_key", re: /-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/ },
  { name: "bearer_secret", re: /Authorization["']?\s*[:=]\s*["']Bearer\s+[A-Za-z0-9._-]{20,}/ },
];

const IMPORT_RE =
  /(?:import\s+(?:[\s\S]*?\s+from\s+)?|require\s*\(\s*)["']([^"']+)["']/g;
const RAW_COLOR_RE = /(?<![\w-])#[0-9a-fA-F]{6}\b/;
const CUSTOM_FONT_RE =
  /\bfont-family\s*:\s*(?!inherit\b|var\(\s*--font-(?:geist-sans|geist-mono)\b)/i;
const RAW_WRITE_RE = /\b(?:updateEntity|patchEntity|setProperty|deleteEntity)\s*\(/;

const IGNORED_DIRS = new Set([
  ".git",
  ".lodge",
  "node_modules",
  "dist",
  "build",
  ".next",
  ".vite",
  "coverage",
]);

const SOURCE_EXTENSIONS = new Set([".ts", ".tsx", ".js", ".jsx", ".css", ".json", ".html"]);

export function collectWorkspaceFiles(cwd: string): Map<string, string> {
  const files = new Map<string, string>();
  function walk(dir: string): void {
    for (const entry of readdirSync(dir)) {
      if (IGNORED_DIRS.has(entry)) continue;
      if (entry === "AGENTS.md" || entry === "CLAUDE.md" || entry === "package-lock.json") continue;
      const full = join(dir, entry);
      const st = statSync(full);
      if (st.isDirectory()) {
        walk(full);
      } else if (st.isFile()) {
        const rel = relative(cwd, full).replace(/\\/g, "/");
        const dotIdx = rel.lastIndexOf(".");
        const ext = dotIdx >= 0 ? rel.slice(dotIdx).toLowerCase() : "";
        if (SOURCE_EXTENSIONS.has(ext) || rel === "package.json") {
          files.set(rel, readFileSync(full, "utf8"));
        }
      }
    }
  }
  walk(cwd);
  return files;
}

function readCustomStylingOptIn(files: Map<string, string>): boolean {
  const raw = files.get("lodge.app.json");
  if (!raw) return false;
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    return parsed.allowCustomStyling === true;
  } catch {
    return false;
  }
}

export function runAppCheck(options: AppCheckOptions): AppCheckResult {
  const issues: CheckIssue[] = [];
  const files = collectWorkspaceFiles(options.cwd);
  const customStylingAllowed = options.allowCustomStyling || readCustomStylingOptIn(files);

  if (!options.branchId && !options.allowMain) {
    issues.push({
      severity: "error",
      rule: "branch_required",
      path: ".lodge/config.json",
      message:
        "Active branch is Main. Create or select a review branch (`lodge branch create <name>` or `lodge branch use <id>`) before pushing, or pass `--allow-main` explicitly.",
    });
  }

  // Validate package.json contract
  const pkgRaw = files.get("package.json");
  if (pkgRaw) {
    try {
      const pkg = JSON.parse(pkgRaw) as { dependencies?: Record<string, string> };
      const deps = pkg.dependencies ?? {};
      for (const [name, version] of Object.entries(deps)) {
        if (VIRTUAL_OR_BUILTIN_DEPS.has(name)) {
          issues.push({
            severity: "error",
            rule: "forbidden_builtin_dependency",
            path: "package.json",
            message: `Remove "${name}" from package.json dependencies — Lodge supplies it natively as a virtual/built-in module.`,
          });
        } else if (typeof version !== "string" || !EXACT_SEMVER.test(version.trim())) {
          issues.push({
            severity: "error",
            rule: "unpinned_dependency",
            path: "package.json",
            message: `Dependency "${name}": "${String(version)}" must use an exact semantic version (e.g. "1.2.3" without ^, ~, git URLs, or moving tags).`,
          });
        }
      }
    } catch (err) {
      issues.push({
        severity: "error",
        rule: "invalid_package_json",
        path: "package.json",
        message: `Invalid package.json: ${err instanceof Error ? err.message : String(err)}`,
      });
    }
  }

  let cssLines = 0;
  let hasGeneratedTypes = false;
  let hasManualModelFile = false;

  for (const [relPath, content] of files.entries()) {
    if (relPath.endsWith("lodge.generated.ts")) hasGeneratedTypes = true;
    if (relPath.endsWith("/model.ts") || relPath === "model.ts") hasManualModelFile = true;

    // 1. Secret scan on every file
    for (const pat of SECRET_PATTERNS) {
      if (pat.re.test(content)) {
        issues.push({
          severity: "error",
          rule: "secret_detected",
          path: relPath,
          message: `Potential credential (${pat.name}) detected in app source. Never place Lodge API keys or secrets in application files.`,
        });
      }
    }

    // 2. Script checks
    if (/\.(tsx?|jsx?)$/.test(relPath) && !relPath.endsWith(".d.ts")) {
      IMPORT_RE.lastIndex = 0;
      let match: RegExpExecArray | null;
      while ((match = IMPORT_RE.exec(content)) !== null) {
        const spec = match[1] ?? "";
        const normalized = spec.startsWith("node:") ? spec.slice(5) : spec;
        const rootPkg = normalized.split("/")[0] ?? "";
        if (spec.startsWith("node:") || NODE_ONLY_MODULES.has(rootPkg)) {
          issues.push({
            severity: "error",
            rule: "node_only_import",
            path: relPath,
            message: `Node-only import "${spec}" cannot run in Lodge App Workspace browser bundles.`,
          });
        }
      }

      if (RAW_WRITE_RE.test(content) && !content.includes("applyOperation")) {
        issues.push({
          severity: "warning",
          rule: "prefer_governed_operations",
          path: relPath,
          message:
            "Found direct entity write call without `applyOperation`. Durable writes in operational apps should use governed Ontology Operations (`applyOperation`).",
        });
      }
    }

    // 3. CSS & styling checks
    if (relPath.endsWith(".css")) {
      const lineCount = content.split("\n").length;
      cssLines += lineCount;
      if (!customStylingAllowed) {
        if (RAW_COLOR_RE.test(content)) {
          issues.push({
            severity: "warning",
            rule: "hardcoded_palette_color",
            path: relPath,
            message:
              "Hardcoded hex colors break Lodge light/dark theme alignment. Use semantic tokens (`bg-background`, `text-foreground`, `border-border`, `var(--...)`) or set `\"allowCustomStyling\": true` in lodge.app.json if custom branding was requested.",
          });
        }
        if (CUSTOM_FONT_RE.test(content)) {
          issues.push({
            severity: "warning",
            rule: "custom_font_override",
            path: relPath,
            message:
              "Custom `font-family` departs from Lodge's native typography (`var(--font-geist-sans)` / `inherit`).",
          });
        }
      }
    }
  }

  if (!customStylingAllowed && cssLines > 250) {
    issues.push({
      severity: "warning",
      rule: "excessive_custom_css",
      path: "src/",
      message: `Workspace contains ${cssLines} lines of custom CSS (>250). Prefer Lodge's built-in Tailwind semantic utilities and neutral workbench baseline over parallel stylesheets.`,
    });
  }

  if (hasManualModelFile && !hasGeneratedTypes) {
    issues.push({
      severity: "warning",
      rule: "missing_generated_types",
      path: "src/",
      message:
        "Found manual `model.ts` without `lodge.generated.ts`. Run `lodge types` so entity/operation types stay synced with your Lodge ontology instead of drifting by hand.",
    });
  }

  // 4. Optional local TypeScript typecheck
  if (!options.skipTypecheck && existsSync(join(options.cwd, "tsconfig.json"))) {
    const localTsc = join(options.cwd, "node_modules", ".bin", "tsc");
    const tscBin = existsSync(localTsc) ? localTsc : "tsc";
    const res = spawnSync(tscBin, ["--noEmit", "--pretty", "false"], {
      cwd: options.cwd,
      encoding: "utf8",
      timeout: 30_000,
    });
    if (res.error && (res.error as NodeJS.ErrnoException).code === "ENOENT") {
      issues.push({
        severity: "warning",
        rule: "tsc_unavailable",
        path: "tsconfig.json",
        message: "TypeScript (`tsc`) not found on PATH or in node_modules; skipped local typecheck.",
      });
    } else if (res.status !== 0) {
      const output = `${res.stdout ?? ""}\n${res.stderr ?? ""}`.trim();
      const preview = output.split("\n").slice(0, 12).join("\n");
      issues.push({
        severity: "error",
        rule: "typecheck_failed",
        path: "tsconfig.json",
        message: `TypeScript check failed:\n${preview}`,
      });
    }
  }

  const hasFailure = issues.some(
    (issue) => issue.severity === "error" || (options.strict && issue.severity === "warning")
  );
  return {
    ok: !hasFailure,
    issues,
    fileCount: files.size,
    cssLines,
  };
}
