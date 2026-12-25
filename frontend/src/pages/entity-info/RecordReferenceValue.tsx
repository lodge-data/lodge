import { Link } from "react-router-dom";

import { useI18n } from "@/lib/i18n";
import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";
import {
  ENTITY_PREVIEW_RELATIONSHIP_LIMIT,
  ontologyEntityDetailPath,
} from "@/modules/network-analysis/entityDetailPaths";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";

interface ReferencedRecord {
  id: string;
  canonical_name: string | null;
  project_id?: string | null;
}

/** The smallest single read: the name and owning project are all a link needs. */
function referencePath(id: string): string {
  return ontologyEntityDetailPath(id, {
    relationshipLimit: ENTITY_PREVIEW_RELATIONSHIP_LIMIT,
    facetLimit: 1,
  });
}

/**
 * A property value that holds a record id, shown as a link to that record
 * when the reader can open it, in this project or another. An id that names
 * no readable record stays as the id itself, so the value is never hidden.
 */
export function RecordReferenceValue({ id }: { id: string }) {
  const { t: i18nT } = useI18n();
  const record = useAssetFetch<ReferencedRecord>(referencePath(id));
  const projectId = record.status === "ready" ? record.data.project_id : null;
  if (record.status !== "ready" || !projectId) {
    return <span className="break-all font-mono text-xs">{id}</span>;
  }
  const resolved = record.data;
  const name = resolved.canonical_name?.trim() || i18nT("Unnamed record");
  return (
    <span className="inline-flex min-w-0 flex-wrap items-baseline gap-x-1.5">
      <Link
        to={getAssetKindMeta("entity").detailPath(projectId, resolved.id)}
        className="min-w-0 break-words text-primary underline-offset-2 hover:underline"
        data-testid="record-reference-link"
      >
        {name}
      </Link>
      <span className="break-all font-mono text-caption text-muted-foreground">{id}</span>
    </span>
  );
}
