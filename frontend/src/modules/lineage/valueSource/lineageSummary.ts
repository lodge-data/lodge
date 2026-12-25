import type { LineageResponse } from "../api";

/** What a value's upstream chain says at a glance. */
export interface LineageSummary {
  /** The original sources the reader may see by name, nearest first. */
  originals: string[];
  /** Original sources the reader may not see or that have no name. */
  unnamedOriginals: number;
  /** The longest path from an original source to the value, in steps. */
  steps: number;
  /** The read stopped at a limit, so the chain may go further. */
  partial: boolean;
}

/**
 * The originals of a value's chain (upstream assets nothing else feeds) and
 * how many steps the longest path takes. A redacted node counts but is never
 * named.
 */
export function summarizeLineage(chain: LineageResponse): LineageSummary {
  const key = (kind: string, id: string) => `${kind}:${id}`;
  const fed = new Set(chain.edges.map((edge) => key(edge.downstream_kind, edge.downstream_id)));
  const origin = key(chain.origin.kind, chain.origin.id);
  const upstream = chain.nodes.filter((node) => key(node.kind, node.id) !== origin);
  const roots = upstream
    .filter((node) => !fed.has(key(node.kind, node.id)))
    .sort((left, right) => left.depth - right.depth);
  const named = roots.filter((node) => node.accessible && node.name).map((node) => node.name as string);
  const limits = chain.limits;
  return {
    originals: [...new Set(named)],
    unnamedOriginals: roots.length - named.length,
    steps: upstream.reduce((deepest, node) => Math.max(deepest, Math.abs(node.depth)), 0),
    partial: Boolean(limits && (limits.node_limit_reached || limits.edge_limit_reached || limits.time_limit_reached)),
  };
}

type Translate = (message: string, values?: Record<string, string | number>) => string;

/** The summary in one line: "From Invoices sheet · 2 steps". */
export function lineageText(summary: LineageSummary, t: Translate): string {
  const sources = summary.originals.length + summary.unnamedOriginals;
  if (sources === 0) return t("No upstream recorded");
  const from =
    summary.unnamedOriginals === 0 && summary.originals.length === 1
      ? t("From {name}", { name: summary.originals[0] as string })
      : t("{count, plural, one {From # source} other {From # sources}}", { count: sources });
  const steps = t("{count, plural, one {# step} other {# steps}}", { count: summary.steps });
  return summary.partial ? t("{from} · {steps} or more", { from, steps }) : t("{from} · {steps}", { from, steps });
}
