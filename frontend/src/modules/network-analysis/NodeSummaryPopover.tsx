import { useSurfaceActive } from "@/components/ui/surface-activity";
import { useNodeSummaryBriefRead } from "./useNodeSummaryBriefRead";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  IconPencil,
  IconX,
} from "@tabler/icons-react";
import { NodeSummaryResizeHandle } from "./NodeSummaryResizeHandle";
import { useNodeSummaryResize } from "./useNodeSummaryResize";
import { useI18n } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import { avatarUrlFor } from "@/modules/workspace/avatarApi";
import { entityPagePath } from "./entityDetailPaths";
import { useNodeSummaryConnectionsRead, useNodeSummaryRead } from "./useNodeSummaryRead";
import {
  NodeSummaryBody,
  NodeSummaryConnectionsSkeleton,
  NodeSummaryLinks,
  type CardLinkRow,
} from "./NodeSummaryBody";
import {
  resolveCardHref,
  resolveNodeSummaryCard,
  safeCardUrl,
  type NodeSummaryCardConfig,
  type NodeSummaryCardOptions,
} from "./nodeSummaryCard";
import {
  NodeSummaryCardEditor,
  type NodeSummaryCardDraft,
} from "./NodeSummaryCardEditor";
import type { EntityTypeCardEntry } from "./useEntityTypeCards";
import {
  buildDisplayFacts,
  hasDisplayValue,
  formatOperationalFactValue,
  formatReferenceFactValue,
  humanize,
  isOperationalFactKey,
  operationalFactEntries,
  referenceFactEntries,
} from "./entityDetailFacts";
import type { GraphNode } from "./types";
import { NodeSummaryBrief } from "./NodeSummaryBrief";
import { NodeSummaryRelationships } from "./NodeSummaryRelationships";
import { useNodeSummaryDrag } from "./useNodeSummaryDrag";
import { useNodeSummaryLayout } from "./useNodeSummaryLayout";
/** How many property rows the card shows. The card is a glance, not the
 *  inspector — the full record lives behind "Open details". */
const MAX_FACT_ROWS = 5;
interface NodeSummaryPopoverProps {
  nodeId: string;
  /** Click point in viewport (client) coordinates. */
  x: number;
  y: number;
  projectId: string;
  /** The rendered graph node, when the id is in the current graph window.
   *  Geographic assets selected off a trail have no node; the card then
   *  renders entirely from the fetched detail. */
  node: GraphNode | undefined;
  /** Whether a detail side panel exists to hand off to. False in app-workspace
   *  embeds, where this card is the only inspection surface. */
  canOpenDetails: boolean;
  /** Author customization (default + per-type overrides), or null for the
   *  built-in card (curated facts, stats, no image, no links). Resolved here
   *  rather than by the caller because the entity type can arrive with the
   *  detail fetch when the node is not in the graph window. */
  cardOptions: NodeSummaryCardOptions | null;
  /** Per-entity-type templates saved on the ontology — the third rung of the
   *  resolution ladder, under embed/pane config, over the curated default. */
  typeCards?: ReadonlyMap<string, EntityTypeCardEntry>;
  /** Whether this operator may edit the type's card template in place
   *  (ontology.schema.write; embeds never can — their bridge refuses the
   *  entitlements read). */
  canEditCard?: boolean;
  /** Persists an edited template for the type (null clears back to the
   *  curated default). The pane owns the PATCH and the refetch. */
  onSaveTypeCard?: (
    entityType: string,
    config: NodeSummaryCardConfig | null,
  ) => Promise<void>;
  /** Delivers an `action` link click to the embedding app. Absent outside
   *  app embeds; action links without a receiver do not render. */
  onCardLink?: (action: string, nodeId: string) => void;
  onOpenDetails: (nodeId: string) => void;
  /** Walk a governed relationship at this card's current anchor. */
  onNavigate?: (nodeId: string) => void;
  /** Opens the entity's own page. Absent, the card links to it directly in
   *  a new tab; an embed frame cannot open tabs (sandboxed), so it supplies
   *  a receiver that asks its host to. */
  onOpenEntityPage?: (nodeId: string) => void;
  onClose: () => void;
  /** Optional pane boundary. Portalled cards otherwise clamp to the viewport. */
  boundaryElement?: HTMLElement | null;
  /** What the clicked mark asserts about this entity, when it is a mark and
   *  not a node: a place on the all-time map names its dates here. */
  contextRows?: string[];
}
/**
 * Compact entity card anchored at the click point. A node click opens this
 * by default — in the full workspace and in app-workspace embeds alike — and
 * the side panel only opens from the card's "Open details" action. Stats
 * render synchronously from the graph node; properties arrive from the
 * entity summary read, and connections (or the degree, without a node) from
 * a second read that only the cards showing them make.
 */
export function NodeSummaryPopover({
  nodeId,
  x,
  y,
  projectId,
  node,
  canOpenDetails,
  cardOptions,
  typeCards,
  canEditCard = false,
  onSaveTypeCard,
  onCardLink,
  onOpenDetails,
  onNavigate,
  onOpenEntityPage,
  onClose,
  boundaryElement,
  contextRows,
}: NodeSummaryPopoverProps) {
  const surfaceActive = useSurfaceActive();
  const { t: i18nT } = useI18n();
  const cardRef = useRef<HTMLDivElement>(null);
  const fetchState = useNodeSummaryRead(nodeId, projectId, "summary");
  const drag = useNodeSummaryDrag(cardRef, boundaryElement);
  const resize = useNodeSummaryResize(cardRef, boundaryElement);
  const layout = useNodeSummaryLayout(
    cardRef,
    boundaryElement,
    x,
    y,
    drag.dragged ?? resize.anchor,
  );
  // Outside-mousedown and Escape both dismiss, mirroring NodeContextMenu.
  useEffect(() => {
    const handleMouseDown = (event: MouseEvent) => {
      if (cardRef.current && !cardRef.current.contains(event.target as Node)) {
        onClose();
      }
    };
    const handleEsc = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", handleMouseDown);
    document.addEventListener("keydown", handleEsc);
    return () => {
      document.removeEventListener("mousedown", handleMouseDown);
      document.removeEventListener("keydown", handleEsc);
    };
  }, [onClose]);
  const detail = fetchState.status === "loaded" ? fetchState.detail : null;
  const properties = useMemo(() => detail?.properties ?? {}, [detail]);
  const resolvedEntityType = detail?.entity_type ?? node?.entity_type ?? null;
  const typeEntry = resolvedEntityType
    ? typeCards?.get(resolvedEntityType)
    : undefined;
  const card = useMemo(
    () =>
      resolveNodeSummaryCard(cardOptions, resolvedEntityType) ??
      typeEntry?.card ??
      null,
    [cardOptions, resolvedEntityType, typeEntry],
  );
  const briefState = useNodeSummaryBriefRead(nodeId, projectId, card?.brief);
  const { state: extendedState, connections: wantsConnections } =
    useNodeSummaryConnectionsRead(nodeId, projectId, resolvedEntityType, card);
  const extended =
    extendedState.status === "loaded" ? extendedState.detail : null;
  const displayName =
    detail?.profile?.display_name ??
    detail?.canonical_name ??
    node?.label ??
    nodeId;
  const titleProperty = card?.title_property
    ? properties[card.title_property]
    : null;
  const title =
    typeof titleProperty === "string" || typeof titleProperty === "number"
      ? String(titleProperty)
      : displayName;
  const entityType = resolvedEntityType;
  const mentionCount = detail?.mention_count ?? node?.mention_count ?? null;
  const sourceCount =
    detail?.source_documents?.length ?? node?.source_document_count ?? null;
  const connectionCount = card?.brief
    ? briefState.status === "loaded" ? briefState.brief.relationships_total : null
    : extended?.relationships_window?.total ?? node?.metrics.degree ?? null;
  const showStats = card?.stats !== false;
  const facts = useMemo(() => {
    if (!detail) return [];
    // An author field list is authoritative: exactly those keys, in that
    // order, however many carry values. The curated default stays capped
    // because it is a heuristic, not a choice.
    if (card?.fields) {
      return card.fields.flatMap((key): Array<[string, unknown]> => {
        const value = properties[key];
        return hasDisplayValue(value) ? [[key, value]] : [];
      });
    }
    const display = buildDisplayFacts(properties, displayName);
    return [
      ...operationalFactEntries(display),
      ...referenceFactEntries(display),
    ].slice(0, MAX_FACT_ROWS);
  }, [card, detail, displayName, properties]);

  const contextSummary =
    detail && !card?.fields && facts.length === 0
      ? detail.context_summary.trim()
      : "";

  // The card is configured BY editing the card: the draft seeds from what is
  // currently displayed, so "edit" always starts from what the operator sees.
  const [draft, setDraft] = useState<NodeSummaryCardDraft | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const editing = draft !== null;
  const editable = Boolean(
    canEditCard &&
      onSaveTypeCard &&
      resolvedEntityType &&
      fetchState.status === "loaded",
  );
  const availableProperties = useMemo(
    () =>
      Object.keys(properties)
        .filter((key) => hasDisplayValue(properties[key]))
        .sort(),
    [properties],
  );
  const valueFor = (key: string): string => {
    const value = properties[key];
    if (!hasDisplayValue(value)) return "—";
    return isOperationalFactKey(key)
      ? formatOperationalFactValue(key, value)
      : formatReferenceFactValue(key, value);
  };
  const startEditing = () => {
    setSaveFailed(false);
    setDraft({
      title_property: card?.title_property ?? null,
      fields: facts.map(([key]) => key),
      image: card?.image === true,
      stats: card?.stats !== false,
      links: card?.links ?? [],
    });
  };
  const saveDraft = async (config: NodeSummaryCardConfig | null) => {
    if (!onSaveTypeCard || !resolvedEntityType) return;
    setSaving(true);
    setSaveFailed(false);
    try {
      await onSaveTypeCard(resolvedEntityType, config);
      setDraft(null);
    } catch {
      setSaveFailed(true);
    } finally {
      setSaving(false);
    }
  };
  const submitDraft = () => {
    if (!draft) return;
    const config: NodeSummaryCardConfig = { fields: draft.fields };
    if (draft.title_property) config.title_property = draft.title_property;
    if (!draft.stats) config.stats = false;
    if (draft.image) config.image = true;
    if (draft.links.length > 0) config.links = draft.links;
    void saveDraft(config);
  };
  // ``image: true`` shows THE ENTITY'S PICTURE — its avatar, which the
  // server already resolves through upload -> agent -> avatar_property.
  // The card must match every list and inspector that shows the same
  // picture, so it asks the same endpoint instead of picking an arbitrary
  // attached-media file. A 404 (no picture) hides the slot via onError.
  const wantsAvatar = card?.image === true;
  const [avatarFailed, setAvatarFailed] = useState(false);
  const imageUrl = useMemo(() => {
    if (card && typeof card.image === "object") {
      const raw = properties[card.image.property];
      return typeof raw === "string" ? safeCardUrl(raw) : null;
    }
    if (wantsAvatar && !avatarFailed) return avatarUrlFor("entity", nodeId);
    return null;
  }, [avatarFailed, card, nodeId, properties, wantsAvatar]);

  const links = useMemo(() => {
    const rows: CardLinkRow[] = (card?.links ?? []).flatMap((link): CardLinkRow[] => {
      const href = link.href ? resolveCardHref(link.href, nodeId, properties) : null;
      const action = link.action && onCardLink ? link.action : null;
      // A link renders only once it leads somewhere: href templates wait
      // for the properties they substitute, action links need a receiver.
      if (!href && !action) return [];
      return [
        {
          label: link.label,
          href,
          onClick: action ? () => onCardLink?.(action, nodeId) : null,
        },
      ];
    });
    // The entity's own page, always last: a new tab from the pane, or the
    // embed host's doing, since a sandboxed frame cannot open tabs itself.
    rows.push(
      onOpenEntityPage
        ? { label: i18nT("Open entity page"), href: null, onClick: () => onOpenEntityPage(nodeId), external: true }
        : { label: i18nT("Open entity page"), href: entityPagePath(projectId, nodeId), onClick: null },
    );
    return rows;
  }, [card, i18nT, nodeId, onCardLink, onOpenEntityPage, projectId, properties]);

  if (!surfaceActive) return null;
  return (
    <div
      ref={cardRef}
      data-testid="node-summary-popover"
      className={`fixed z-[70] max-h-[calc(100vh-1rem)] flex flex-col overflow-hidden [overflow-wrap:anywhere] rounded border border-border bg-popover shadow-lg ${
        editing ? "w-80" : "w-[26rem]"
      }`}
      style={{ ...layout, ...resize.size }}
    >
      <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto pb-5">
      {/* The header is the drag handle: pointer drag, or focus it and use the
       *  arrow keys (Shift for larger steps). Its buttons and the editing
       *  select keep their own clicks and keys. */}
      <div
        tabIndex={0}
        role="group"
        aria-roledescription={i18nT("draggable card header")}
        aria-label={i18nT("Move card: drag, or use the arrow keys")}
        data-testid="node-summary-drag-handle"
        {...drag.handleProps}
        className="flex cursor-grab touch-none select-none items-start justify-between gap-2 border-b border-border px-3 py-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring data-[dragging=true]:cursor-grabbing"
      >
        <div className="min-w-0 flex-1">
          {editing && draft ? (
            <select
              value={draft.title_property ?? ""}
              onChange={(event) =>
                setDraft({
                  ...draft,
                  title_property: event.target.value || null,
                })
              }
              aria-label={i18nT("Card title property")}
              className="h-6 w-full rounded border border-border bg-background px-1 text-caption font-medium text-foreground"
            >
              <option value="">{i18nT("Entity name")}</option>
              {availableProperties.map((key) => (
                <option key={key} value={key}>
                  {humanize(key)}
                </option>
              ))}
            </select>
          ) : (
            <div className="whitespace-pre-wrap text-xs font-medium text-foreground">
              {title}
            </div>
          )}
          {entityType ? (
            <div className="text-caption capitalize text-muted-foreground">
              {humanize(entityType)}
            </div>
          ) : null}
        </div>
        <span className="flex shrink-0 items-center">
          {editable && !editing ? (
            <Button
              type="button"
              variant="ghost"
              size="icon-xs"
              onClick={startEditing}
              aria-label={i18nT("Customize this card for every {value0}", {
                value0: entityType ? humanize(entityType) : "",
              })}
              title={i18nT("Customize card")}
              data-testid="node-summary-edit"
              className="text-muted-foreground hover:text-foreground"
            >
              <IconPencil className="size-3.5" />
            </Button>
          ) : null}
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            onClick={onClose}
            aria-label={i18nT("Close summary")}
            className="shrink-0"
          >
            <IconX className="size-3.5" />
          </Button>
        </span>
      </div>

      {editing && draft ? (
        <NodeSummaryCardEditor
          draft={draft}
          onChange={setDraft}
          availableProperties={availableProperties}
          valueFor={valueFor}
          imageUnavailable={draft.image && avatarFailed}
        />
      ) : (
      <NodeSummaryBody
        contextRows={contextRows}
        imageUrl={imageUrl}
        title={title}
        onImageError={() => setAvatarFailed(true)}
        showStats={showStats}
        counts={{ degree: connectionCount, mentions: mentionCount, sources: sourceCount }}
        facts={facts}
        contextSummary={contextSummary}
        status={fetchState.status}
      >
        {card?.brief ? (
          <NodeSummaryBrief
            state={briefState}
            onNavigate={onNavigate}
          />
        ) : detail && wantsConnections ? (
          extended ? (
            <NodeSummaryRelationships
              relationships={extended.relationships}
              onNavigate={onNavigate}
            />
          ) : extendedState.status === "loading" ? (
            <NodeSummaryConnectionsSkeleton />
          ) : (
            <div className="mt-2 text-caption text-muted-foreground">
              {i18nT("Connections are unavailable.")}
            </div>
          )
        ) : null}
      </NodeSummaryBody>
      )}

      {editing ? (
        <div className="flex items-center gap-1 border-t border-border px-2 py-1.5">
          <Button
            type="button"
            size="xs"
            onClick={submitDraft}
            disabled={saving}
            data-testid="node-summary-save-card"
            className="h-auto min-h-6 min-w-0 flex-1 whitespace-normal text-caption"
          >
            <span>
              {entityType
                ? i18nT("Save for every {value0}", {
                    value0: humanize(entityType),
                  })
                : i18nT("Save card")}
            </span>
          </Button>
          {typeEntry?.card ? (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              onClick={() => void saveDraft(null)}
              disabled={saving}
              className="h-6 shrink-0 px-1.5 text-caption text-muted-foreground"
            >
              {i18nT("Reset")}
            </Button>
          ) : null}
          <Button
            type="button"
            size="xs"
            variant="ghost"
            onClick={() => setDraft(null)}
            disabled={saving}
            className="h-6 shrink-0 px-1.5 text-caption text-muted-foreground"
          >
            {i18nT("Cancel")}
          </Button>
        </div>
      ) : null}
      {editing && saveFailed ? (
        <div className="px-3 pb-1.5 text-caption text-destructive">
          {i18nT("Saving the card failed. Try again.")}
        </div>
      ) : null}

      {!editing ? (
        <NodeSummaryLinks links={links} onOpenDetails={canOpenDetails ? () => onOpenDetails(nodeId) : undefined} />
      ) : null}
      </div>
      <NodeSummaryResizeHandle handleProps={resize.handleProps} />
    </div>
  );
}
