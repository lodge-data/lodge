import type { OntologyLiveStatusGraph } from "@/modules/admin/ontologyCompleteness/extractionBatchApi";
import { formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

export function NetworkBuildCounts({
  graph,
}: {
  graph: OntologyLiveStatusGraph | undefined;
}) {
  const { t: i18nT } = useI18n();
  if (!graph) return null;
  return (
    <span className="min-w-0 text-xs tabular-nums text-muted-foreground">
      {graph.entities === null || graph.relationships === null
        ? i18nT("Network not built yet")
        : i18nT(
            "Last built network: {entities} entities · {relationships} relationships",
            {
              entities: formatNumber(graph.entities),
              relationships: formatNumber(graph.relationships),
            },
          )}
    </span>
  );
}
