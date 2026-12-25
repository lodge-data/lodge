import { useMemo, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import { useHeldItems } from "@/modules/admin/dataAccess/useHeldItems";
import type { LineageResponse } from "../api";
import { AssetLineageGraph } from "../AssetLineageGraph";
import { lineageNodeKey } from "../lineageFolding";
import { SourceTrail, SourceTrailProgress } from "./SourceTrail";
import { trailAssetKeys, trailRoots, type TrailPath } from "./trailModel";
import { heldTableText } from "./trailText";
import { PanelError, PanelSkeleton } from "./ValueSourcePanels";
import { useSourceTrail, type SourceTrail as Trail } from "./useSourceTrail";
import { useValueLineage, type Load } from "./useValueSource";
import type { ValueSource } from "./valueSourceModel";

/** Fill the dialog, but never shrink the steps past legible on a narrow screen. */
const VALUE_LINEAGE_FIT = { padding: 0.06, minZoom: 0.55 };

type View = "trail" | "lineage";

const NO_SOURCES: ValueSource[] = [];

/** Every table the value reads from or its trail stopped at, so a held one can say so. */
function tablesOf(sources: readonly ValueSource[], paths: readonly TrailPath[]): string[] {
  return [
    ...sources.filter((source) => source.kind === "datatable").map((source) => source.id),
    ...paths.flatMap((path) => (path.end.kind === "error" ? [path.end.tableId] : [])),
  ];
}

/**
 * Where one value came from. The source trail follows the value's own row
 * back through every step to the spreadsheet cell it started in; full lineage
 * draws the assets around that trail, with every input off it folded.
 */
export function ValueLineageDialog({
  title,
  subtitle,
  chain,
  sources,
  empty,
  failure,
  projectId,
  onClose,
}: {
  title: string;
  subtitle: string | null;
  chain: Load<LineageResponse>;
  sources: ValueSource[] | null;
  /** The value has no source because nothing has set it. */
  empty: boolean;
  /** A read the value's sources depend on failed. */
  failure: Extract<Load<unknown>, { status: "error" }> | null;
  projectId: string | null;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [view, setView] = useState<View>("trail");
  const roots = useMemo(() => trailRoots(sources ?? NO_SOURCES), [sources]);
  const trail = useSourceTrail(roots);
  const tables = useMemo(() => tablesOf(sources ?? NO_SOURCES, trail.paths), [sources, trail.paths]);
  const held = useHeldItems(projectId, "datatable", tables);
  const label = subtitle ? `${title} · ${subtitle}` : title;
  const tab = (value: View, text: string) => (
    <button
      type="button"
      role="tab"
      aria-selected={view === value}
      data-testid={`value-lineage-view-${value}`}
      onClick={() => setView(value)}
      className={`rounded-sm px-2.5 py-1 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
        view === value ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"
      }`}
    >
      {text}
    </button>
  );
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent
        className="flex h-[min(88dvh,860px)] w-[min(96vw,1280px)] max-w-[96vw] flex-col gap-0 overflow-hidden p-0 sm:max-w-[min(96vw,1280px)]"
        data-testid="value-lineage-dialog"
      >
        <DialogHeader className="shrink-0 border-b border-border px-5 py-4 pr-12">
          <DialogTitle className="break-words text-base">
            {i18nT("Where {value0} comes from", { value0: label })}
          </DialogTitle>
          <DialogDescription>
            {view === "trail"
              ? i18nT(
                  "Read from the top: the spreadsheet cell the value started in, each row and step it passed through, and the value.",
                )
              : i18nT(
                  "Data flows from the original sources on the left to this value on the right. Inputs off the trail are folded. Double-click a step to open it.",
                )}
          </DialogDescription>
          <div role="tablist" aria-label={i18nT("View")} className="mt-2 inline-flex w-fit gap-1 rounded-md bg-muted p-0.5">
            {tab("trail", i18nT("Source trail"))}
            {tab("lineage", i18nT("Full lineage"))}
          </div>
        </DialogHeader>
        {held.size > 0 ? (
          <p role="status" className="shrink-0 border-b border-border bg-amber-500/10 px-5 py-2 text-xs text-amber-800 dark:text-amber-200">
            {heldTableText(i18nT)}
          </p>
        ) : null}
        <div className="relative min-h-0 flex-1">
          {failure ? (
            <PanelError load={failure} />
          ) : !sources ? (
            <div className="px-5 py-4">
              {view === "trail" ? <SourceTrailProgress /> : null}
              <PanelSkeleton rows={4} />
            </div>
          ) : view === "trail" ? (
            <SourceTrail
              trail={trail}
              sources={sources}
              empty={empty}
              valueLabel={label}
              projectId={projectId}
              held={held}
            />
          ) : (
            <ValueLineageGraph chain={chain} sources={sources} projectId={projectId} trail={trail} held={held} />
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function ValueLineageGraph({
  chain,
  sources,
  projectId,
  trail,
  held,
}: {
  chain: Load<LineageResponse>;
  sources: ValueSource[];
  projectId: string | null;
  trail: Trail;
  /** Tables hidden until someone confirms a sheet change; the dialog says so above. */
  held: ReadonlySet<string>;
}) {
  const { t: i18nT } = useI18n();
  const lineage = useValueLineage(chain, sources, projectId);
  const followed = useMemo(() => {
    const keys = trailAssetKeys(trail.paths);
    for (const source of sources) {
      keys.add(lineageNodeKey(source.kind, source.id));
      if (source.mappingId) keys.add(lineageNodeKey("tabular_ontology_mapping", source.mappingId));
    }
    return keys;
  }, [trail.paths, sources]);
  const downstream = useMemo<LineageResponse | null>(
    () =>
      lineage.status === "ready"
        ? { origin: lineage.data.graph.origin, nodes: [], edges: [] }
        : null,
    [lineage],
  );
  if (sources.length === 0) {
    return (
      <p className="px-5 py-4 text-sm text-muted-foreground">
        {i18nT("No upstream sources are recorded for this value.")}
      </p>
    );
  }
  if (lineage.status === "error") return <PanelError load={lineage} />;
  if (lineage.status === "loading" || !downstream) {
    return (
      <div className="px-3 py-2">
        <PanelSkeleton rows={4} />
      </div>
    );
  }
  const { graph: read, unread: failedReads } = lineage.data;
  // A held table reads as missing. The note above explains it, so it is named
  // for what it is and not counted as a read that failed.
  const unread = failedReads.filter((id) => !held.has(id)).length;
  const graph = held.size
    ? {
        ...read,
        nodes: read.nodes.map((node) =>
          node.kind === "datatable" && held.has(node.id) && !node.name
            ? { ...node, name: i18nT("Hidden until confirmed") }
            : node,
        ),
      }
    : read;
  return (
    <div className="flex h-full flex-col">
      {unread > 0 ? (
        <p role="status" className="shrink-0 border-b border-border bg-amber-500/10 px-5 py-2 text-xs text-amber-800 dark:text-amber-200">
          {i18nT(
            "{count, plural, one {# part of this lineage could not be read, so it may be incomplete.} other {# parts of this lineage could not be read, so it may be incomplete.}}",
            { count: unread },
          )}
        </p>
      ) : null}
      <AssetLineageGraph
        originKind={graph.origin.kind}
        originId={graph.origin.id}
        upstream={graph}
        downstream={downstream}
        markOriginalSources
        followedKeys={followed}
        fit={VALUE_LINEAGE_FIT}
        className="min-h-0 w-full flex-1 rounded-none border-0"
      />
    </div>
  );
}
