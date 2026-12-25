import {
  ShellArchiveIcon,
  ShellChevronDownIcon,
  ShellFolderIcon,
  ShellPanelLeftCollapseIcon,
  ShellPanelLeftExpandIcon,
} from "@/components/layout/ShellIcons";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { cn } from "@/lib/utils";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import { useEffect, useState } from "react";
import type { AssetKind } from "./api";
import type { WorkspaceFilters } from "./FilterBar";
import { getAssetKindMeta } from "./assetKindMeta";
import { ASSET_KINDS_ALLOWLIST } from "./projectWorkspaceFilters";
import { useWorkspaceEntityFacets } from "./useWorkspaceEntityFacets";
import { withLibraryScope } from "./projectLibraryScope";
import { useProjectLibraryFacets } from "./useProjectLibraryFacets";

const KIND_ORDER: readonly AssetKind[] = [
  "document",
  "file",
  "video",
  "datatable",
  "entity",
  "spreadsheet_workspace",
  "document_workspace",
  "video_workspace",
  "network_workspace",
  "workflow_automation",
  "transform",
  "model",
  "app_workspace",
  "published_dataset",
];

const KIND_LABELS: Partial<Record<AssetKind, LocalizedText>> = {
  document: defineText("Documents"),
  file: defineText("Files"),
  video: defineText("Videos"),
  datatable: defineText("Data tables"),
  entity: defineText("Entities"),
  spreadsheet_workspace: defineText("Spreadsheets"),
  document_workspace: defineText("Docs"),
  video_workspace: defineText("Videos"),
  network_workspace: defineText("Network workspaces"),
  workflow_automation: defineText("Pipelines"),
  transform: defineText("Transforms"),
  model: defineText("AI models"),
  app_workspace: defineText("Apps"),
  published_dataset: defineText("Publications"),
};
const EXPAND_TYPE_SIDEBAR = defineText("Expand type sidebar");
const COLLAPSE_TYPE_SIDEBAR = defineText("Collapse type sidebar");
const EXPAND_ENTITIES = defineText("Expand Entities");
const COLLAPSE_ENTITIES = defineText("Collapse Entities");

export function ProjectLibraryNavigation({
  projectId,
  onFolders,
  filters,
  onChange,
}: {
  projectId: string | undefined;
  onFolders?: () => void;
  filters: WorkspaceFilters;
  onChange: (next: WorkspaceFilters) => void;
}) {
  const { t: i18nT } = useI18n();
  const libraryFacets = useProjectLibraryFacets(
    projectId,
    filters.includeArchived,
  );
  const countFacets =
    libraryFacets.status === "ready" ? libraryFacets.facets : [];
  const countsLoading = libraryFacets.status === "loading";
  const facetByKind = new Map(countFacets.map((facet) => [facet.kind, facet]));
  const kinds = KIND_ORDER.filter((kind) =>
    ASSET_KINDS_ALLOWLIST.includes(kind),
  );
  const selectedKind =
    filters.kinds.length === 1 ? filters.kinds[0] : undefined;
  const allSelected =
    filters.kinds.length === 0 && filters.entityTypes.length === 0;
  const [entitiesExpanded, setEntitiesExpanded] = useState(
    () => selectedKind === "entity" || filters.entityTypes.length > 0,
  );
  const [collapsed, setCollapsed] = useState(false);
  const { state: entityFacets, retryFacets } = useWorkspaceEntityFacets(
    projectId,
    entitiesExpanded && !collapsed,
    "",
  );
  const entityTypes =
    entityFacets.status === "ready" ? entityFacets.facets.entity_types : [];

  useEffect(() => {
    if (filters.entityTypes.length > 0) setEntitiesExpanded(true);
  }, [filters.entityTypes.length]);

  return (
    <nav
      aria-label={i18nT("Library folders")}
      aria-busy={countsLoading}
      className={cn(
        "flex shrink-0 flex-col border-r bg-muted/20 transition-[width]",
        collapsed ? "w-12" : "w-56 lg:w-60",
      )}
      data-testid="project-library-navigation"
    >
      {onFolders && (
        <button
          className="h-8 shrink-0 border-b px-3 text-left text-xs hover:bg-muted focus-visible:ring-1"
          onClick={onFolders}
        >
          {i18nT("Folders")}
        </button>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
        <div
          className={cn(
            "flex h-6 items-center",
            collapsed ? "justify-center" : "justify-between px-2",
          )}
        >
          <p
            className={cn(
              "text-caption font-semibold text-muted-foreground",
              collapsed && "sr-only",
            )}
          >
            {i18nT("Browse")}
          </p>
          <LightweightTooltip
            label={i18nT(
              collapsed ? EXPAND_TYPE_SIDEBAR : COLLAPSE_TYPE_SIDEBAR,
            )}
          >
            <button
              type="button"
              aria-label={i18nT(
                collapsed ? EXPAND_TYPE_SIDEBAR : COLLAPSE_TYPE_SIDEBAR,
              )}
              aria-expanded={!collapsed}
              onClick={() => setCollapsed((value) => !value)}
              className="flex h-7 w-7 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {collapsed ? (
                <ShellPanelLeftExpandIcon className="h-4 w-4" />
              ) : (
                <ShellPanelLeftCollapseIcon className="h-4 w-4" />
              )}
            </button>
          </LightweightTooltip>
        </div>
        <LibraryNavButton
          active={allSelected}
          count={
            libraryFacets.status === "ready"
              ? countFacets.reduce((sum, facet) => sum + facet.count, 0)
              : undefined
          }
          countLoading={countsLoading}
          compact={collapsed}
          label={i18nT("All items")}
          onClick={() => onChange(withLibraryScope(filters, []))}
        >
          <ShellFolderIcon className="h-4 w-4" />
        </LibraryNavButton>

        <div className="mt-2 border-t pt-2">
          <p
            className={cn(
              "px-2 pb-1 text-caption font-semibold text-muted-foreground",
              collapsed && "sr-only",
            )}
          >
            {i18nT("Types")}
          </p>
          {kinds.map((kind) => {
            const facet = facetByKind.get(kind);
            const meta = getAssetKindMeta(kind);
            const active = selectedKind === kind;
            const hasSubcategories = kind === "entity";
            return (
              <div key={kind}>
                <div className="flex min-w-0 items-center">
                  {hasSubcategories && !collapsed ? (
                    <LightweightTooltip
                      label={i18nT(
                        entitiesExpanded ? COLLAPSE_ENTITIES : EXPAND_ENTITIES,
                      )}
                    >
                      <button
                        type="button"
                        aria-expanded={entitiesExpanded}
                        aria-label={i18nT(
                          entitiesExpanded
                            ? COLLAPSE_ENTITIES
                            : EXPAND_ENTITIES,
                        )}
                        onClick={() =>
                          setEntitiesExpanded((expanded) => !expanded)
                        }
                        className="flex h-8 w-5 shrink-0 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <ShellChevronDownIcon
                          className={cn(
                            "h-3 w-3 transition-transform",
                            !entitiesExpanded && "-rotate-90",
                          )}
                        />
                      </button>
                    </LightweightTooltip>
                  ) : !collapsed ? (
                    <span className="w-5 shrink-0" aria-hidden />
                  ) : null}
                  <LibraryNavButton
                    active={active}
                    count={facet?.count}
                    countLoading={countsLoading}
                    compact={collapsed}
                    label={i18nT(KIND_LABELS[kind] ?? meta.displayName)}
                    onClick={() => onChange(withLibraryScope(filters, [kind]))}
                  >
                    <meta.Icon
                      className={cn("h-4 w-4", meta.accentTextClass)}
                    />
                  </LibraryNavButton>
                </div>
                {hasSubcategories && entitiesExpanded && !collapsed && (
                  <div
                    className="mb-1 ml-9 border-l pl-1"
                    aria-label={i18nT("Entity types")}
                  >
                    {entityFacets.status === "idle" && (
                      <p
                        className="px-2 py-1 text-xs text-muted-foreground"
                        role="status"
                      >
                        {i18nT("Loading…")}
                      </p>
                    )}
                    {entityFacets.status === "error" && (
                      <div className="px-2 py-1 text-xs">
                        <p role="status">{i18nT(entityFacets.message)}</p>
                        <button
                          type="button"
                          className="underline"
                          onClick={retryFacets}
                        >
                          {i18nT("Retry")}
                        </button>
                      </div>
                    )}
                    {entityFacets.status === "ready" &&
                      entityTypes.length === 0 && (
                        <p
                          className="px-2 py-1 text-xs text-muted-foreground"
                          role="status"
                        >
                          {i18nT("No entity types")}
                        </p>
                      )}
                    {entityTypes.map((entityType) => (
                      <button
                        key={entityType.name}
                        type="button"
                        onClick={() =>
                          onChange(
                            withLibraryScope(
                              filters,
                              ["entity"],
                              [entityType.name],
                            ),
                          )
                        }
                        className={cn(
                          "flex h-7 w-full min-w-0 items-center gap-2 rounded-sm px-2 text-left text-xs hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                          selectedKind === "entity" &&
                            filters.entityTypes.length === 1 &&
                            filters.entityTypes[0] === entityType.name
                            ? "bg-accent font-medium text-accent-foreground"
                            : "text-muted-foreground",
                        )}
                      >
                        <span className="min-w-0 flex-1 truncate">
                          {entityType.name}
                        </span>
                        <span className="tabular-nums text-caption text-muted-foreground">
                          {entityType.count}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
        {libraryFacets.status === "error" && (
          <p className="sr-only" role="status">
            {i18nT(libraryFacets.message)}
          </p>
        )}
      </div>

      <div className="border-t p-2">
        <LibraryNavButton
          active={filters.includeArchived}
          compact={collapsed}
          label={i18nT("Include archived")}
          onClick={() =>
            onChange({
              ...filters,
              includeArchived: !filters.includeArchived,
            })
          }
          pressed={filters.includeArchived}
        >
          <ShellArchiveIcon className="h-4 w-4" />
        </LibraryNavButton>
      </div>
    </nav>
  );
}

function LibraryNavButton({
  active,
  children,
  count,
  countLoading = false,
  compact = false,
  label,
  onClick,
  pressed,
}: {
  active: boolean;
  children: React.ReactNode;
  count?: number;
  countLoading?: boolean;
  compact?: boolean;
  label: string;
  onClick: () => void;
  pressed?: boolean;
}) {
  const button = (
    <button
      type="button"
      aria-label={label}
      aria-current={pressed === undefined && active ? "page" : undefined}
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        "flex h-8 min-w-0 flex-1 items-center gap-2 rounded-sm px-2 text-left text-xs hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        compact && "w-8 flex-none justify-center px-0",
        active
          ? "bg-accent font-medium text-accent-foreground"
          : "text-foreground/80",
      )}
    >
      <span className="shrink-0" aria-hidden>
        {children}
      </span>
      {!compact && <span className="min-w-0 flex-1 truncate">{label}</span>}
      {!compact && countLoading && (
        <span
          className="w-3 animate-pulse text-center text-caption text-muted-foreground"
          aria-hidden
        >
          —
        </span>
      )}
      {!compact && !countLoading && count !== undefined && (
        <span className="tabular-nums text-caption text-muted-foreground">
          {count}
        </span>
      )}
    </button>
  );

  return compact ? (
    <LightweightTooltip label={label} className="flex w-full justify-center">
      {button}
    </LightweightTooltip>
  ) : (
    button
  );
}
