import { HistoryMenu } from "@/modules/lineage/valueHistory/HistoryMenu";
import { ValueHistoryPanel } from "../valueHistory/ValueHistoryPanel";
import { lodgeHistoryReader } from "../valueHistory/valueHistoryApi";
import { IconChevronRight } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { ValueMenuRequest, ValueRef } from "./valueMenuRequest";
import { sourcesFromProvenance, sourcesFromTrace, type ValueSource } from "./valueSourceModel";
import { isEmptyFactValue } from "@/pages/entity-info/entityFactsModel";
import { useResolvedProjectId, useValueRecords, useValueSource } from "./useValueSource";
import { moveMenuFocus, useMenuDismiss, useMenuPlacement } from "./valueMenuFrame";
import { ValueMenuHeader as Header } from "./ValueMenuHeader";
import { PanelError, PanelSkeleton, SourcesPanel, WhyPanel } from "./ValueSourcePanels";
import { ValueLineageDialog } from "./ValueLineageDialog";
import { lineageText, summarizeLineage } from "./lineageSummary";
import { ValueBreakdownView } from "./ValueBreakdownView";
import { signedInBreakdownReader } from "./valueBreakdownApi";

type Panel = "menu" | "sources" | "why" | "history";

/**
 * Lodge's menu for one right-clicked value: where it was read from, what is
 * upstream of it, and why it has that value. A derived value opens as a
 * breakdown of its inputs (how it was made, how they group, the records in
 * each group); each record opens the same menu. `request.x/y` are viewport
 * coordinates of this document.
 */
export function ValueSourceMenu({
  request,
  projectId,
  onClose,
}: {
  request: ValueMenuRequest;
  projectId: string | null;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const ref = useRef<HTMLDivElement>(null);
  const placement = useMenuPlacement(ref, request.x, request.y);
  const derived = request.derived || request.refs.length > 1;
  const [selected, setSelected] = useState<ValueRef | null>(
    derived ? null : (request.refs[0] ?? null),
  );
  // An opener that names no project leaves it to the value: a derived
  // value's first input names the one the viewer may see, once for the list.
  const resolved = useResolvedProjectId(projectId, derived ? request.refs[0] : undefined);
  const menuProjectId = resolved.projectId;
  const read = useMemo(
    () => (menuProjectId ? signedInBreakdownReader(menuProjectId) : null),
    [menuProjectId],
  );
  // The lineage dialog and the breakdown table replace the menu on screen.
  // The menu stays mounted under them, so each keeps what it already read.
  const [showingLineage, setShowingLineage] = useState(false);
  const [tableOpen, setTableOpen] = useState(false);
  const covered = showingLineage || tableOpen;

  // The dialogs close themselves on Escape, and a resize (the lineage graph
  // going full screen, say) must not close them.
  useMenuDismiss(onClose, !covered);

  // Focus moves out of the app frame, so Escape reaches this document. Items
  // still loading are disabled and cannot take focus; the dialog then does.
  useEffect(() => {
    if (covered) return;
    const first = ref.current?.querySelector<HTMLElement>("a,button:not(:disabled)");
    (first ?? ref.current)?.focus();
  }, [selected, covered]);

  return createPortal(
    <>
      {/* Catches the dismissing click anywhere, over app frames too: a click
          inside a frame never reaches this document. */}
      {covered ? null : (
        <div
          aria-hidden
          className="fixed inset-0 z-[80]"
          onMouseDown={onClose}
          onContextMenu={(event) => {
            event.preventDefault();
            onClose();
          }}
        />
      )}
      <div
        ref={ref}
        role="dialog"
        tabIndex={-1}
        aria-label={t("Where this value came from")}
        className={cn(
          "fixed z-[81] flex max-w-[calc(100vw-16px)] outline-none flex-col overflow-hidden rounded border border-border bg-popover text-popover-foreground shadow-lg",
          derived ? "w-96" : "w-80",
          covered && "hidden",
        )}
        style={placement}
        onKeyDown={moveMenuFocus}
        onClick={(event) => {
          // Clicks inside the lineage dialog bubble here through its portal;
          // the graph handles those itself.
          if (event.defaultPrevented && !covered) onClose();
        }}
      >
        {selected ? (
          <ValueMenuBody
            valueRef={selected}
            projectIdHint={menuProjectId}
            onBack={derived ? () => setSelected(null) : null}
            onShowLineage={() => setShowingLineage(true)}
            lineageOpen={showingLineage}
            onClose={onClose}
          />
        ) : null}
        {derived ? (
          // Kept mounted under a selected input, so Back returns to the same
          // drill level without reading it again.
          <div className={selected ? "hidden" : "flex min-h-0 flex-col"} inert={selected !== null}>
            {read ? (
              <HistoryMenu reader={lodgeHistoryReader} request={request} selected={null}>
                <ValueBreakdownView request={request} read={read} onSelect={setSelected} onTableOpenChange={setTableOpen} />
              </HistoryMenu>
            ) : resolved.failure ? (
              <>
                <Header title={request.label ?? t("Computed value")} onBack={null} />
                <PanelError load={resolved.failure} />
              </>
            ) : (
              <PanelSkeleton rows={4} />
            )}
          </div>
        ) : null}
      </div>
    </>,
    document.body,
  );
}

function MenuItem({
  label,
  detail,
  href,
  onClick,
  loading,
  disabled,
}: {
  label: string;
  detail?: string | null;
  href?: string | null;
  onClick?: () => void;
  loading?: boolean;
  disabled?: boolean;
}) {
  const className =
    "flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs hover:bg-surface-hover focus-visible:bg-accent focus-visible:outline-none disabled:opacity-50 disabled:hover:bg-transparent";
  const trailing = loading ? (
    <Skeleton className="h-3 w-16" />
  ) : detail ? (
    <span className="min-w-0 truncate text-caption text-muted-foreground" title={detail}>
      {detail}
    </span>
  ) : null;
  if (href) {
    return (
      <a data-lodge-source-link data-menu-item href={href} target="_blank" rel="noopener noreferrer" className={className}>
        <span className="shrink-0">{label}</span>
        {trailing}
      </a>
    );
  }
  return (
    <button type="button" data-menu-item onClick={onClick} disabled={disabled || loading} className={className}>
      <span className="shrink-0">{label}</span>
      <span className="flex min-w-0 items-center gap-1">
        {trailing}
        {onClick ? (
          <IconChevronRight size={12} aria-hidden className="shrink-0 text-muted-foreground" />
        ) : null}
      </span>
    </button>
  );
}

/** What "View source row" says beside it. */
function sourceSummary(
  sources: ValueSource[] | null,
  empty: boolean,
  t: ReturnType<typeof useI18n>["t"],
) {
  if (!sources) return null;
  if (sources.length === 0) return empty ? t("No value yet") : t("None recorded");
  if (sources.length === 1) return sources[0]?.name ?? null;
  return t("{value0} sources", { value0: sources.length });
}

function ValueMenuBody({
  valueRef,
  projectIdHint,
  onBack,
  onShowLineage,
  lineageOpen,
  onClose,
}: {
  valueRef: ValueRef;
  projectIdHint: string | null;
  onBack: (() => void) | null;
  onShowLineage: () => void;
  lineageOpen: boolean;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [panel, setPanel] = useState<Panel>("menu");
  const source = useValueSource(valueRef, projectIdHint);
  const { upstream, provenance, projectId } = source;
  const property = valueRef.property;
  const sources = useMemo(() => {
    if (upstream.status !== "ready") return null;
    if (!provenance) return sourcesFromTrace(upstream.data, projectId);
    if (provenance.status !== "ready") return null;
    const rows = sourcesFromProvenance(provenance.data.records, projectId, upstream.data);
    // A record tagged without a property traces its name. A record whose
    // name has no recorded row (made by hand, say) keeps what feeds it.
    return property || rows.length > 0 ? rows : sourcesFromTrace(upstream.data, projectId);
  }, [property, provenance, upstream, projectId]);
  // The record's current value, read with its sources: a value with no source
  // that is also empty was never set, rather than set by something unrecorded.
  const records = useValueRecords(
    projectId,
    property && valueRef.entityId ? [valueRef.entityId] : [],
    property ? [property] : [],
  );
  const empty =
    sources?.length === 0 &&
    records?.status === "ready" &&
    isEmptyFactValue(records.data[0]?.properties?.[property as string]);
  const failure =
    upstream.status === "error" ? upstream : provenance?.status === "error" ? provenance : null;
  const originName = upstream.status === "ready" ? upstream.data.origin.name : null;
  const title = property ?? originName ?? t("Value");
  const subtitle = property ? originName : null;
  const back = panel === "menu" ? onBack : () => setPanel("menu");

  if (lineageOpen) {
    return (
      <ValueLineageDialog
        title={title}
        subtitle={subtitle}
        chain={source.chain}
        sources={sources}
        empty={empty}
        failure={failure}
        projectId={projectId}
        onClose={onClose}
      />
    );
  }

  if (panel === "history") {
    return (
      <ValueHistoryPanel
        reader={lodgeHistoryReader}
        target={{ kind: "value", ref: valueRef }}
        title={title}
        subtitle={subtitle}
        onBack={back}
      />
    );
  }

  if (panel !== "menu") {
    const panelTitles = {
      sources: t("Source rows"),
      why: t("Why this value"),
    };
    return (
      <>
        <Header title={panelTitles[panel]} subtitle={subtitle ? `${title} · ${subtitle}` : title} onBack={back} />
        <div className="min-h-0 overflow-y-auto py-1">
          {failure ? (
            <PanelError load={failure} />
          ) : !sources ? (
            <PanelSkeleton />
          ) : panel === "sources" ? (
            <SourcesPanel
              sources={sources}
              empty={empty}
              hasMore={provenance?.status === "ready" && provenance.data.hasMore}
              loadingMore={source.loadingMore}
              onLoadMore={() => void source.loadMore()}
            />
          ) : property && provenance?.status === "ready" ? (
            <WhyPanel
              valueRef={{ ...valueRef, property }}
              projectId={projectId}
              provenance={provenance.data}
              sources={sources}
              records={records}
              empty={empty}
            />
          ) : null}
        </div>
      </>
    );
  }

  const single = sources?.length === 1 ? sources[0] : null;
  return (
    <>
      <Header title={title} subtitle={subtitle} onBack={back} />
      <div className="py-1">
        {failure ? (
          <PanelError load={failure} />
        ) : (
          <>
            <MenuItem
              label={sources && sources.length > 1 ? t("View source rows") : t("View source row")}
              loading={!sources}
              disabled={sources?.length === 0}
              detail={sourceSummary(sources, empty, t)}
              href={single?.href ?? null}
              onClick={single?.href ? undefined : () => setPanel("sources")}
            />
            <MenuItem
              label={t("Show lineage")}
              loading={!sources}
              detail={source.chain.status === "ready" ? lineageText(summarizeLineage(source.chain.data), t) : null}
              onClick={onShowLineage}
            />
            {property ? (
              <MenuItem label={t("Why this value")} loading={!sources} onClick={() => setPanel("why")} />
            ) : null}
            <MenuItem label={t("History")} onClick={() => setPanel("history")} />
          </>
        )}
      </div>
    </>
  );
}
