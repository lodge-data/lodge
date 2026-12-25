import {
  ShellBookmarkPlusIcon,
  ShellCategoryIcon,
  ShellChevronDownIcon,
  ShellPlusIcon,
  ShellRefreshIcon,
} from "@/components/layout/ShellIcons";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { Separator } from "@/components/ui/separator";
import type { ProjectWorkspaceCreateSpec } from "@/modules/workspace/projectWorkspaceCreateActions";
import {
  FilterBar,
  type OwnerOption,
  type WorkspaceFilters,
} from "@/modules/workspace/FilterBar";
import { ResultCount } from "@/modules/workspace/ProjectWorkspaceControls";
import {
  GROUP_BY_LABELS,
  type GroupBy,
  type SavedView,
} from "@/modules/workspace/savedViews";
import { SearchInput } from "@/modules/workspace/SearchInput";
import { SortControl } from "@/modules/workspace/SortControl";
import type {
  SortDirection,
  SortField,
  WorkspaceFacet,
} from "@/modules/workspace/api";
import {
  ViewModeToggle,
  type WorkspaceViewMode,
} from "@/modules/workspace/ViewModeToggle";
import {
  lazy,
  Suspense,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import { defineSourceText, useI18n } from "@/lib/i18n";

const LazyProjectWorkspaceCreateMenu = lazy(() =>
  import("@/modules/workspace/ProjectWorkspaceCreateMenu").then((module) => ({
    default: module.ProjectWorkspaceCreateMenu,
  })),
);
const LazySavedViewsMenu = lazy(() =>
  import("@/modules/workspace/SavedViewsMenu").then((module) => ({
    default: module.SavedViewsMenu,
  })),
);
const LazyGroupByMenu = lazy(() =>
  import("@/modules/workspace/GroupByMenu").then((module) => ({
    default: module.GroupByMenu,
  })),
);

export function ProjectWorkspaceHeader({
  queryText,
  onQueryChange,
  loaded,
  total,
  totalExact,
  ready,
  refreshing,
  onCreate,
  savedViews,
  onOpenSavedViews,
  onApplySavedView,
  onSaveCurrentView,
  onDeleteSavedView,
  groupBy,
  onGroupByChange,
  viewMode,
  onViewModeChange,
  onReload,
}: {
  queryText: string;
  onQueryChange: (q: string) => void;
  loaded: number;
  total: number;
  totalExact: boolean;
  ready: boolean;
  refreshing: boolean;
  onCreate?: (spec: ProjectWorkspaceCreateSpec) => void | Promise<void>;
  savedViews: SavedView[];
  onOpenSavedViews: () => void;
  onApplySavedView: (view: SavedView) => void;
  onSaveCurrentView: () => void;
  onDeleteSavedView: (id: string) => void;
  groupBy: GroupBy;
  onGroupByChange: (next: GroupBy) => void;
  viewMode: WorkspaceViewMode;
  onViewModeChange: (next: WorkspaceViewMode) => void;
  onReload: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [createMenuRequested, setCreateMenuRequested] = useState(false);
  const [savedViewsMenuRequested, setSavedViewsMenuRequested] = useState(false);
  const [savedViewsMenuOpen, setSavedViewsMenuOpen] = useState(false);
  const [groupByMenuRequested, setGroupByMenuRequested] = useState(false);
  const [groupByMenuOpen, setGroupByMenuOpen] = useState(false);

  return (
    <header className="flex min-h-10 items-center gap-1.5 border-b px-2 py-1">
      <h1 className="sr-only">{i18nT("Library")}</h1>
      <p className="sr-only">
        {i18nT(
          "Everything in this project — documents, data, entities, networks, publications.",
        )}
      </p>
      <SearchInput
        value={queryText}
        onCommit={onQueryChange}
        className="h-7 min-w-32 flex-1 sm:max-w-72"
      />
      <ResultCount
        loaded={loaded}
        total={total}
        totalExact={totalExact}
        ready={ready}
        refreshing={refreshing}
        queryText={queryText}
      />
      <div className="ml-auto flex shrink-0 items-center gap-1">
        {onCreate && createMenuRequested ? (
          <Suspense
            fallback={
              <WorkspaceHeaderButton
                data-testid="workspace-new"
                aria-label={i18nT("New asset")}
                title={i18nT("New")}
                disabled
                iconOnly
                tooltip={defineSourceText("New asset")}
              >
                <ShellPlusIcon className="h-4 w-4" />
              </WorkspaceHeaderButton>
            }
          >
            <LazyProjectWorkspaceCreateMenu onCreate={onCreate} defaultOpen />
          </Suspense>
        ) : onCreate ? (
          <WorkspaceHeaderButton
            data-testid="workspace-new"
            aria-label={i18nT("New asset")}
            title={i18nT("New")}
            onClick={() => setCreateMenuRequested(true)}
            iconOnly
            tooltip={defineSourceText("New asset")}
          >
            <ShellPlusIcon className="h-4 w-4" />
          </WorkspaceHeaderButton>
        ) : null}
        {savedViewsMenuRequested ? (
          <Suspense
            fallback={
              <WorkspaceHeaderButton
                className="gap-0.5 px-1.5"
                disabled
                data-testid="saved-views-trigger"
                aria-label={i18nT("Saved views")}
                title={i18nT("Saved views")}
                tooltip={defineSourceText("Saved views")}
              >
                <ShellBookmarkPlusIcon className="h-3.5 w-3.5" />
                <ShellChevronDownIcon className="-ml-1 h-3 w-3 opacity-60" />
              </WorkspaceHeaderButton>
            }
          >
            <LazySavedViewsMenu
              views={savedViews}
              onOpen={onOpenSavedViews}
              onApply={onApplySavedView}
              onSaveCurrent={onSaveCurrentView}
              onDelete={onDeleteSavedView}
              open={savedViewsMenuOpen}
              onOpenChange={setSavedViewsMenuOpen}
            />
          </Suspense>
        ) : (
          <WorkspaceHeaderButton
            className="gap-0.5 px-1.5"
            data-testid="saved-views-trigger"
            aria-label={i18nT("Saved views")}
            title={i18nT("Saved views")}
            tooltip={defineSourceText("Saved views")}
            onClick={() => {
              onOpenSavedViews();
              setSavedViewsMenuRequested(true);
              setSavedViewsMenuOpen(true);
            }}
          >
            <ShellBookmarkPlusIcon className="h-3.5 w-3.5" />
            <ShellChevronDownIcon className="-ml-1 h-3 w-3 opacity-60" />
          </WorkspaceHeaderButton>
        )}
        {groupByMenuRequested ? (
          <Suspense
            fallback={
              <WorkspaceHeaderButton
                className="gap-1 px-1.5"
                disabled
                data-testid="workspace-groupby-trigger"
                aria-label={i18nT("Group by {value0}", {
                  value0: i18nT(GROUP_BY_LABELS[groupBy]),
                })}
                title={i18nT("Group by {value0}", {
                  value0: i18nT(GROUP_BY_LABELS[groupBy]),
                })}
              >
                <ShellCategoryIcon className="h-3.5 w-3.5" />
                {i18nT(GROUP_BY_LABELS[groupBy])}
              </WorkspaceHeaderButton>
            }
          >
            <LazyGroupByMenu
              value={groupBy}
              onChange={onGroupByChange}
              open={groupByMenuOpen}
              onOpenChange={setGroupByMenuOpen}
            />
          </Suspense>
        ) : (
          <WorkspaceHeaderButton
            className="gap-1 px-1.5"
            data-testid="workspace-groupby-trigger"
            aria-label={i18nT("Group by {value0}", {
              value0: i18nT(GROUP_BY_LABELS[groupBy]),
            })}
            title={i18nT("Group by {value0}", {
              value0: i18nT(GROUP_BY_LABELS[groupBy]),
            })}
            onClick={() => {
              setGroupByMenuRequested(true);
              setGroupByMenuOpen(true);
            }}
          >
            <ShellCategoryIcon className="h-3.5 w-3.5" />
            {i18nT(GROUP_BY_LABELS[groupBy])}
          </WorkspaceHeaderButton>
        )}
        <ViewModeToggle value={viewMode} onChange={onViewModeChange} />
        <WorkspaceHeaderButton
          aria-label={i18nT("Reload workspace")}
          title={i18nT("Reload workspace")}
          onClick={onReload}
          data-testid="workspace-reload"
          iconOnly
          tooltip={defineSourceText("Reload workspace")}
        >
          <ShellRefreshIcon className="h-4 w-4" />
        </WorkspaceHeaderButton>
      </div>
    </header>
  );
}

function WorkspaceHeaderButton({
  className,
  iconOnly = false,
  children,
  tooltip,
  ...props
}: ComponentProps<"button"> & { iconOnly?: boolean; tooltip?: ReactNode }) {
  const button = (
    <button
      type="button"
      className={[
        "inline-flex h-7 shrink-0 items-center justify-center rounded-sm border bg-background text-xs font-medium shadow-xs transition-colors hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50",
        iconOnly ? "w-7 px-0" : "gap-1 px-1.5",
        className ?? "",
      ].join(" ")}
      {...props}
    >
      {children}
    </button>
  );
  if (!tooltip) return button;
  const trigger = props.disabled ? (
    <span className="inline-flex">{button}</span>
  ) : (
    button
  );
  return <LightweightTooltip label={tooltip}>{trigger}</LightweightTooltip>;
}

export function ProjectWorkspaceFilterRow({
  projectId,
  filters,
  facets,
  owners,
  sort,
  direction,
  onFiltersChange,
  onSortChange,
}: {
  projectId: string | undefined;
  filters: WorkspaceFilters;
  facets: WorkspaceFacet[];
  owners: OwnerOption[];
  sort: SortField;
  direction: SortDirection;
  onFiltersChange: (next: WorkspaceFilters) => void;
  onSortChange: (nextSort: SortField, nextDirection: SortDirection) => void;
}) {
  return (
    <>
      <div className="flex min-h-8 flex-col gap-1 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
        <FilterBar
          projectId={projectId}
          filters={filters}
          facets={facets}
          owners={owners}
          onChange={onFiltersChange}
          showLibraryScope={false}
        />
        <div className="px-2">
          <SortControl
            sort={sort}
            direction={direction}
            onChange={onSortChange}
          />
        </div>
      </div>
      <Separator />
    </>
  );
}
