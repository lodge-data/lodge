import { defineText, type LocalizedText } from "@/lib/i18n";
import type { OperationRunSummary } from "@/modules/approvals/api";
import { humanize } from "@/modules/approvals/operationReview";

/** One quote check the run recorded under ``result.citation_verification``:
 * whether a cited quote was found where the citation says it is. */
export interface CitationCheck {
  key: string;
  /** Which cited item this is, for a person, as parts the row joins with
   * " · ": "Facts 1" from the pointer ``/facts/0`` (the parameter's label and
   * the 1-based position), or "Citation 2" when only its position is known.
   * Localized text, resolved at render so a locale switch relabels it. */
  item: LocalizedText[];
  /** The start of the item's claim or quote, read from the parameter values
   * the same card displays; null when that value is not on the card. */
  snippet: string | null;
  /** The whole claim or quote the snippet starts, for a hover title. */
  snippetFull: string | null;
  /** Where the citation points: a page number or a chunk locator. */
  locator: string | null;
  status: string;
  foundOnPages: number[];
}

export interface CitationCheckSummary {
  checks: CitationCheck[];
  verified: number;
  problems: number;
}

const STATUS_LABELS: Record<string, LocalizedText> = {
  verified: defineText("Verified"),
  mismatch: defineText("Quote not on cited page"),
  page_not_found: defineText("Page not found"),
  chunk_not_found: defineText("Passage not found"),
};

export function citationStatusLabel(status: string): LocalizedText {
  return STATUS_LABELS[status] ?? status.replaceAll("_", " ");
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function text(value: unknown): string | null {
  if (typeof value === "string" && value.trim()) return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return null;
}

function locatorOf(entry: Record<string, unknown>): string | null {
  const page = text(entry.page);
  if (page) return `p. ${page}`;
  const chunk =
    text(entry.chunk) ?? text(entry.chunk_index) ?? text(entry.chunk_id);
  return chunk ? `§ ${chunk}` : null;
}

/** Longest snippet shown inline; the full text rides on the row's title. */
const CITATION_SNIPPET_CHARS = 60;

/** RFC 6901 pointer tokens: ``/facts/0/quote`` -> ``["facts", "0", "quote"]``. */
function pointerTokens(pointer: string): string[] | null {
  if (!pointer.startsWith("/")) return null;
  return pointer
    .slice(1)
    .split("/")
    .map((token) => token.replaceAll("~1", "/").replaceAll("~0", "~"));
}

function isArrayIndex(token: string): boolean {
  return /^(0|[1-9]\d*)$/.test(token);
}

/** A person's name for the item at ``pointer``: each ``key/index`` pair reads
 * "<name> <position>" and a key with no index reads "<name>", where the name
 * is the parameter's label for the top-level key (from ``parameterLabels``)
 * and the humanized key otherwise; an index inside an index (a nested array)
 * reads "Item 2". ``/facts/0/sources/1`` is ["Facts 1", "Sources 2"]. Null
 * when the pointer is not one. Names are operator identifiers, shown as is. */
export function citationItemLabel(
  pointer: string,
  parameterLabels: ReadonlyMap<string, string> = new Map(),
): LocalizedText[] | null {
  const tokens = pointerTokens(pointer);
  if (!tokens?.length) return null;
  const parts: LocalizedText[] = [];
  for (let at = 0; at < tokens.length; at += 1) {
    const token = tokens[at];
    const next = tokens[at + 1];
    const name = (at === 0 && parameterLabels.get(token)) || humanize(token);
    if (isArrayIndex(token)) {
      parts.push(defineText("Item {value0}", { value0: Number(token) + 1 }));
    } else if (next !== undefined && isArrayIndex(next)) {
      parts.push(
        defineText("{name} {position}", { name, position: Number(next) + 1 }),
      );
      at += 1;
    } else if (token) {
      parts.push(name);
    }
  }
  return parts.length ? parts : null;
}

/** Keys that hold what a cited item says, most specific first. */
const CLAIM_KEYS = ["claim", "statement", "fact", "text", "quote"] as const;

/** The value at ``pointer`` inside the parameter values the card displays.
 * Only ``editable_fields.parameters`` is read: it is exactly what the card
 * renders for this viewer, and nothing is read when values are withheld. */
function displayedValueAt(
  run: Pick<OperationRunSummary, "editable_fields" | "parameters_withheld">,
  pointer: string,
): unknown {
  if (run.parameters_withheld) return undefined;
  const tokens = pointerTokens(pointer);
  if (!tokens?.length) return undefined;
  const [name, ...rest] = tokens;
  const field = run.editable_fields?.parameters?.find(
    (param) => param.name === name,
  );
  if (!field) return undefined;
  let node: unknown = field.value;
  for (const token of rest) {
    const record = asRecord(node);
    if (Array.isArray(node) && isArrayIndex(token)) node = node[Number(token)];
    else if (record && Object.hasOwn(record, token)) node = record[token];
    else return undefined;
  }
  return node;
}

function claimText(item: unknown): string | null {
  const entry = asRecord(item);
  if (!entry) return null;
  for (const key of CLAIM_KEYS) {
    const value = entry[key];
    if (typeof value === "string" && value.trim())
      return value.trim().replace(/\s+/g, " ");
  }
  return null;
}

function snippetOf(full: string): string {
  if (full.length <= CITATION_SNIPPET_CHARS) return full;
  const cut = full.slice(0, CITATION_SNIPPET_CHARS);
  const space = cut.lastIndexOf(" ");
  return `${(space > CITATION_SNIPPET_CHARS / 2 ? cut.slice(0, space) : cut).trimEnd()}…`;
}

/** The run's quote checks, or null when it recorded none. Read defensively:
 * the field is written by the citation verifier, and a run whose result is
 * withheld from the caller arrives with an empty result. */
export function citationChecks(
  run: Pick<
    OperationRunSummary,
    "result" | "editable_fields" | "parameters_withheld"
  >,
): CitationCheckSummary | null {
  const raw = run.result?.citation_verification;
  const list = Array.isArray(raw)
    ? raw
    : Array.isArray(asRecord(raw)?.items)
      ? (asRecord(raw)?.items as unknown[])
      : null;
  if (!list?.length) return null;
  const parameterLabels = new Map(
    (run.editable_fields?.parameters ?? []).flatMap((param) =>
      param.label ? [[param.name, param.label] as const] : [],
    ),
  );
  const checks: CitationCheck[] = [];
  list.forEach((value, position) => {
    const entry = asRecord(value);
    const status = entry ? text(entry.status) : null;
    if (!entry || !status) return;
    const path = typeof entry.path === "string" ? entry.path : null;
    const full = path ? claimText(displayedValueAt(run, path)) : null;
    checks.push({
      key: `${position}`,
      item: (path ? citationItemLabel(path, parameterLabels) : null) ?? [
        defineText("Citation {value0}", { value0: position + 1 }),
      ],
      snippet: full ? snippetOf(full) : null,
      snippetFull: full,
      locator: locatorOf(entry),
      status,
      foundOnPages: Array.isArray(entry.found_on_pages)
        ? entry.found_on_pages.filter(
            (page): page is number => typeof page === "number",
          )
        : [],
    });
  });
  if (!checks.length) return null;
  const verified = checks.filter((check) => check.status === "verified").length;
  return { checks, verified, problems: checks.length - verified };
}
