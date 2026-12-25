import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import { CitationsList } from "@/modules/lineage/CitationsList";
import { CITATION_KIND_REGISTRY } from "@/modules/lineage/citationSurfaces";
import type { AssetKind } from "@/modules/workspace/api";
import { useI18n } from "@/lib/i18n";

interface AssetCitationsSectionProps {
  projectId: string | undefined;
  assetKind: AssetKind;
  assetId: string | undefined;
}

/** Bottom-of-info-page wrapper for citations (lineage redesign).
 *
 * Same shape as :class:`AssetLineageSection`: a compact workbench section
 * and the per-asset citation list inside. Drop this into any asset
 * info page that should expose its citations. Renders nothing
 * until the route params resolve, AND renders nothing when the
 * kind's citation surface status is ``"none"`` (e.g., NetworkMapping,
 * Conversation — kinds that don't have a citation UI by design).
 *
 * Add the section to a NEW kind's info page and flip the kind's
 * ``status: "deferred"`` to ``"wired"`` in
 * :mod:`./citationSurfaces`. The backend parity test
 * ``test_citation_kind_registry_parity.py`` enforces every
 * AssetKind has an entry, so drift is caught at CI time.
 */
export function AssetCitationsSection({
  projectId,
  assetKind,
  assetId,
}: AssetCitationsSectionProps) {
  const { t: i18nT } = useI18n();
  if (!projectId || !assetId) return null;
  const config = CITATION_KIND_REGISTRY[assetKind];
  if (config?.status === "none") return null;
  return (
    <AssetInfoSection title={i18nT("Citations")}>
      <CitationsList kind={assetKind} assetId={assetId} projectId={projectId} />
    </AssetInfoSection>
  );
}
