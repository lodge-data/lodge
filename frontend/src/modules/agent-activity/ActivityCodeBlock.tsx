import { useState } from "react";
import { IconCheck, IconCode, IconCopy } from "@tabler/icons-react";
import { PrismAsyncLight as SyntaxHighlighter } from "react-syntax-highlighter";
import bash from "react-syntax-highlighter/dist/esm/languages/prism/bash";
import javascript from "react-syntax-highlighter/dist/esm/languages/prism/javascript";
import json from "react-syntax-highlighter/dist/esm/languages/prism/json";
import markup from "react-syntax-highlighter/dist/esm/languages/prism/markup";
import python from "react-syntax-highlighter/dist/esm/languages/prism/python";
import sql from "react-syntax-highlighter/dist/esm/languages/prism/sql";
import tsx from "react-syntax-highlighter/dist/esm/languages/prism/tsx";
import typescript from "react-syntax-highlighter/dist/esm/languages/prism/typescript";
import yaml from "react-syntax-highlighter/dist/esm/languages/prism/yaml";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";

SyntaxHighlighter.registerLanguage("bash", bash);
SyntaxHighlighter.registerLanguage("javascript", javascript);
SyntaxHighlighter.registerLanguage("json", json);
SyntaxHighlighter.registerLanguage("markup", markup);
SyntaxHighlighter.registerLanguage("python", python);
SyntaxHighlighter.registerLanguage("sql", sql);
SyntaxHighlighter.registerLanguage("tsx", tsx);
SyntaxHighlighter.registerLanguage("typescript", typescript);
SyntaxHighlighter.registerLanguage("yaml", yaml);

const LANGUAGE_LABELS: Record<string, LocalizedText> = {
  bash: defineText("Shell"),
  javascript: defineText("JavaScript"),
  json: defineText("JSON"),
  markup: defineText("HTML"),
  python: defineText("Python"),
  // "query" is a plain search string (semantic / keyword search tools), not
  // executable code, so it renders unhighlighted under a neutral label.
  query: defineText("Query"),
  sql: defineText("SQL"),
  tsx: defineText("TypeScript"),
  typescript: defineText("TypeScript"),
  yaml: defineText("YAML"),
  text: defineText("Code"),
};

// Languages rendered as plain text (no Prism grammar).
const PLAIN_LANGUAGES = new Set(["text", "query"]);

// One Dark inspired token palette rendered on a fixed dark surface so the code
// reads identically in light and dark app themes, matching the ChatGPT panel.
const CODE_SURFACE = "#0b0d12";
const CODE_HEADER = "#11141b";
const CODE_BASE_COLOR = "#c7cdd6";
const CODE_FONT_FAMILY =
  'ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace';
const PRISM_THEME: Record<string, React.CSSProperties> = {
  // Pin color on both pre and code so untokenized identifiers never inherit the
  // surrounding app foreground (which flips dark in light theme and would
  // vanish against this fixed dark surface).
  'pre[class*="language-"]': {
    color: CODE_BASE_COLOR,
    background: "none",
    fontFamily: CODE_FONT_FAMILY,
  },
  'code[class*="language-"]': {
    color: CODE_BASE_COLOR,
    background: "none",
    fontFamily: CODE_FONT_FAMILY,
    fontSize: "12.5px",
    lineHeight: 1.65,
    direction: "ltr",
    textAlign: "left",
    whiteSpace: "pre",
    tabSize: 2,
  },
  comment: { color: "#5c6370", fontStyle: "italic" },
  prolog: { color: "#5c6370" },
  doctype: { color: "#5c6370" },
  cdata: { color: "#5c6370" },
  punctuation: { color: "#9aa3b2" },
  property: { color: "#e06c75" },
  tag: { color: "#e06c75" },
  boolean: { color: "#d19a66" },
  number: { color: "#d19a66" },
  constant: { color: "#d19a66" },
  symbol: { color: "#d19a66" },
  deleted: { color: "#e06c75" },
  selector: { color: "#98c379" },
  "attr-name": { color: "#d19a66" },
  string: { color: "#98c379" },
  char: { color: "#98c379" },
  builtin: { color: "#e5c07b" },
  inserted: { color: "#98c379" },
  operator: { color: "#56b6c2" },
  entity: { color: "#56b6c2" },
  url: { color: "#56b6c2" },
  atrule: { color: "#c678dd" },
  "attr-value": { color: "#98c379" },
  keyword: { color: "#c678dd" },
  function: { color: "#61afef" },
  "class-name": { color: "#e5c07b" },
  regex: { color: "#98c379" },
  important: { color: "#c678dd", fontWeight: "bold" },
  variable: { color: "#e06c75" },
};

export function ActivityCodeBlock({
  code,
  language,
  label,
}: {
  code: string;
  language?: string;
  label?: string;
}) {
  const { t: i18nT } = useI18n();
  const [copied, setCopied] = useState(false);
  const resolved = resolveLanguage(language, code);
  const displayLabel = label ?? i18nT(LANGUAGE_LABELS[resolved] ?? "Code");

  const handleCopy = () => {
    void navigator.clipboard?.writeText(code).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };

  return (
    <div
      className="overflow-hidden rounded-lg border border-border/50"
      style={{ background: CODE_SURFACE }}
    >
      <div
        className="flex items-center justify-between px-2.5 py-1.5"
        style={{ background: CODE_HEADER }}
      >
        <div className="flex items-center gap-1.5 text-caption font-medium text-slate-300">
          <IconCode className="h-3.5 w-3.5 text-slate-400" aria-hidden />
          {displayLabel}
        </div>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-caption text-slate-400 transition-colors hover:bg-white/5 hover:text-slate-200"
          aria-label={i18nT("Copy code")}
        >
          {copied ? (
            <>
              <IconCheck className="h-3 w-3" aria-hidden />
              {i18nT("Copied")}
            </>
          ) : (
            <IconCopy className="h-3 w-3" aria-hidden />
          )}
        </button>
      </div>
      <div className="max-h-64 overflow-auto">
        {PLAIN_LANGUAGES.has(resolved) ? (
          // PrismAsyncLight throws on a missing/unregistered language, so
          // plain snippets (search queries, undetected code) render as a bare
          // pre with the same metrics as the highlighted variant.
          <pre
            style={{
              margin: 0,
              padding: "10px 12px",
              background: "transparent",
              color: CODE_BASE_COLOR,
              fontFamily: CODE_FONT_FAMILY,
              fontSize: "12px",
              lineHeight: 1.55,
              whiteSpace: "pre",
            }}
          >
            <code style={{ background: "transparent", color: CODE_BASE_COLOR }}>
              {code}
            </code>
          </pre>
        ) : (
          <SyntaxHighlighter
            language={resolved}
            style={PRISM_THEME}
            customStyle={{
              margin: 0,
              padding: "10px 12px",
              background: "transparent",
              color: CODE_BASE_COLOR,
              fontSize: "12px",
            }}
            codeTagProps={{
              style: { background: "transparent", color: CODE_BASE_COLOR },
            }}
            wrapLongLines={false}
          >
            {code}
          </SyntaxHighlighter>
        )}
      </div>
    </div>
  );
}

function resolveLanguage(language: string | undefined, code: string): string {
  const explicit = normalizeLanguage(language);
  if (explicit) return explicit;
  return detectLanguage(code);
}

function normalizeLanguage(language?: string): string | null {
  if (!language) return null;
  const value = language.toLowerCase().trim();
  const map: Record<string, string> = {
    py: "python",
    python: "python",
    sh: "bash",
    shell: "bash",
    bash: "bash",
    zsh: "bash",
    query: "query",
    sql: "sql",
    json: "json",
    js: "javascript",
    javascript: "javascript",
    ts: "typescript",
    typescript: "typescript",
    tsx: "tsx",
    jsx: "tsx",
    yaml: "yaml",
    yml: "yaml",
    html: "markup",
    xml: "markup",
  };
  return map[value] ?? null;
}

function detectLanguage(code: string): string {
  const sample = code.trim();
  if (!sample) return "text";
  if (
    /^\s*(select|with|insert|update|delete|create|alter|drop|merge)\b/i.test(
      sample,
    )
  ) {
    return "sql";
  }
  if (
    /^#!.*\b(bash|sh)\b/.test(sample) ||
    /(^|\n)\s*(bash -lc|rm -rf|mkdir |cd |chmod |export |sudo )/.test(sample) ||
    /(^|\n)\s*\$\s/.test(sample)
  ) {
    return "bash";
  }
  if (
    /\b(def |import |from \w+ import|print\()/.test(sample) ||
    /:\s*\n\s+/.test(sample)
  ) {
    return "python";
  }
  if (/\b(const|let|function|=>|interface|export default)\b/.test(sample)) {
    return /<\/?[a-z][\s\S]*>/i.test(sample) ? "tsx" : "typescript";
  }
  if (/^\s*[[{]/.test(sample) && /[}\]]\s*$/.test(sample)) {
    return "json";
  }
  return "text";
}
