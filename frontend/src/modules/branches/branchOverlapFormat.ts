export interface OverlapSibling {
  label: string;
  raw: string;
  crossProject: boolean;
}

export type ParsedOverlapExample =
  | {
      kind: "relationship";
      name: string;
      rawName: string;
      from: string;
      to: string;
      existing: OverlapSibling[];
    }
  | {
      kind: "operation";
      name: string;
      rawName: string;
      target: string;
      existing: OverlapSibling[];
    }
  | {
      kind: "item";
      label: string;
    };

const REL_PATTERN =
  /^([^\s(]+)\s+\(([^)]+?)\s*->\s*([^)]+?)\)\s+overlaps Main:\s*(.+)$/;
const OP_PATTERN = /^([^\s(]+)\s+\(on\s+([^)]+?)\)\s+overlaps Main:\s*(.+)$/;
const CROSS_PROJECT_SUFFIX = /\s*\(cross-project\)\s*$/i;

/** Turn an internal snake_case/kebab-case identifier into readable product copy. */
export function humanizeIdentifier(raw: string): string {
  const cleaned = raw.trim().replace(/[_-]+/g, " ").replace(/\s+/g, " ");
  if (!cleaned) return raw;
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

function parseSiblings(rawList: string): OverlapSibling[] {
  return rawList
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean)
    .map((entry) => {
      const crossProject = CROSS_PROJECT_SUFFIX.test(entry);
      const raw = entry.replace(CROSS_PROJECT_SUFFIX, "").trim();
      return {
        label: humanizeIdentifier(raw),
        raw,
        crossProject,
      };
    });
}

/** Parse backend overlap check strings into structured rows for clean UI display. */
export function parseOverlapExample(raw: string): ParsedOverlapExample {
  const rel = REL_PATTERN.exec(raw.trim());
  if (rel) {
    return {
      kind: "relationship",
      name: humanizeIdentifier(rel[1]),
      rawName: rel[1],
      from: humanizeIdentifier(rel[2]),
      to: humanizeIdentifier(rel[3]),
      existing: parseSiblings(rel[4]),
    };
  }
  const op = OP_PATTERN.exec(raw.trim());
  if (op) {
    return {
      kind: "operation",
      name: humanizeIdentifier(op[1]),
      rawName: op[1],
      target: humanizeIdentifier(op[2]),
      existing: parseSiblings(op[3]),
    };
  }
  return { kind: "item", label: raw.trim() };
}
