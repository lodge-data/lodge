import type { Citation } from "@/modules/lineage/api";

import { EntityFactRows } from "./EntityFactRows";
import type { EntityDetail } from "./types";
import { useI18n } from "@/lib/i18n";

interface EntityReferenceFactsProps {
  facts: readonly [string, unknown][];
  entity: EntityDetail;
  projectId: string | null;
  citationsByProperty: ReadonlyMap<string, Citation[]> | null;
}

/** The reference facts, collapsed under their own disclosure. Panes that show
 *  properties by default render these inside the panel's Details section. */
export function EntityReferenceFacts({
  facts,
  entity,
  projectId,
  citationsByProperty,
}: EntityReferenceFactsProps) {
  const { t: i18nT } = useI18n();
  if (facts.length === 0) return null;

  return (
    <details className="mt-3 border-t border-border pt-2">
      <summary className="cursor-pointer text-caption font-semibold text-muted-foreground hover:text-foreground">
        {i18nT("Reference details")}
      </summary>
      <div className="mt-1">
        <EntityFactRows
          facts={facts}
          entity={entity}
          projectId={projectId}
          citationsByProperty={citationsByProperty}
        />
      </div>
    </details>
  );
}
