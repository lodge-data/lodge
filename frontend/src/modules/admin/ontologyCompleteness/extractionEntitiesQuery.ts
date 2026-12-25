/** Pure query helpers for the extraction entity browser. Kept out of the
 * component file so the world-only default and the `include_all` reveal are
 * unit-testable and don't trip react-refresh's only-export-components rule. */

export const ENTITY_LIMIT = 200;

export interface AppliedPropertyFilter {
  key: string;
  op: string;
  values: string[];
}

/** Wire format for the backend's repeated ``prop`` query param: parts are
 * percent-encoded because ``:`` and ``,`` are structural delimiters. */
export function propertyFilterParam(filter: AppliedPropertyFilter): string {
  const enc = encodeURIComponent;
  if (filter.op === "exists") return `${enc(filter.key)}:exists`;
  if (filter.op === "between") {
    return `${enc(filter.key)}:between:${enc(filter.values[0])}:${enc(filter.values[1])}`;
  }
  if (filter.op === "in") {
    return `${enc(filter.key)}:in:${filter.values.map(enc).join(",")}`;
  }
  return `${enc(filter.key)}:${filter.op}:${enc(filter.values[0])}`;
}

/** Build the `/ontology/entities` query string. The endpoint defaults to
 * world-only (operational/actor/evidence entities hidden); `showAllStrata`
 * sends `include_all=true` to reveal every stratum. */
export function buildEntityListParams(opts: {
  projectId: string;
  entityType: string;
  documentFilterId: string | null;
  propertyFilters: AppliedPropertyFilter[];
  showAllStrata: boolean;
}): URLSearchParams {
  const params = new URLSearchParams({
    project_id: opts.projectId,
    limit: String(ENTITY_LIMIT),
  });
  if (opts.entityType) params.set("entity_type", opts.entityType);
  // Server-side per-document filter: the endpoint returns every entity
  // contributed by the document, not a client-filtered slice of a capped
  // project-wide list.
  if (opts.documentFilterId) {
    params.set("source_document_id", opts.documentFilterId);
  }
  for (const filter of opts.propertyFilters) {
    params.append("prop", propertyFilterParam(filter));
  }
  if (opts.showAllStrata) params.set("include_all", "true");
  return params;
}
