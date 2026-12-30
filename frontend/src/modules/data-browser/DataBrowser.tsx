import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type MouseEvent,
} from "react";
import {
  IconRefresh,
  IconInfoCircle,
  IconLayoutSidebarLeftCollapse,
  IconLayoutSidebarLeftExpand,
  IconArrowUpRight,
  IconPlus,
} from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useWorkspacePageNavigation } from "@/modules/library-tabs/WorkspacePageNavigation";
import { SearchField } from "@/components/ui/search-field";
import { IconAction } from "@/components/ui/icon-action";
import { Toolbar } from "@/components/ui/toolbar";
import { SelectionBar } from "@/components/ui/selection-bar";
import { FilterChip } from "@/components/ui/chip";
import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { useWorkspaceEntityFacets } from "@/modules/workspace/useWorkspaceEntityFacets";
import { entityPagePath } from "@/modules/network-analysis/entityDetailPaths";
import type { AssetDescriptor, SortField } from "@/modules/workspace/api";
import { defineText, useI18n } from "@/lib/i18n";
import { apiContextScope } from "@/api/readScope";
import { DataRecordList } from "./DataRecordList";
import { DataRecordInspector } from "./DataRecordInspector";
import { NewItemDialog } from "./NewItemDialog";
import { RecordTypeMark } from "./RecordTypeMark";
import { useDataRecords } from "./useDataRecords";

export function DataBrowser({
  projectId,
  viewControl,
  initialType = "",
  refreshToken = 0,
  onDefinition,
  onKinds,
}: {
  projectId: string;
  viewControl?: ReactNode;
  initialType?: string;
  refreshToken?: number;
  onDefinition?: (type: string) => void;
  /** Opens the kinds, where a project without any gets its first. */
  onKinds?: () => void;
}) {
  const { t } = useI18n();
  const openPage = useWorkspacePageNavigation();
  const [type, setType] = useState(initialType);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SortField>("name");
  const [direction, setDirection] = useState<"asc" | "desc">("asc");
  const [tree, setTree] = useState(true);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [detail, setDetail] = useState<string | null>(null);
  const [refreshRevision, setRefreshRevision] = useState(0);
  const [adding, setAdding] = useState(false);
  const canAdd = useProjectEntitlements(projectId).has("ontology.data.write");
  const refreshKey = `${refreshToken}:${refreshRevision}`;
  const anchor = useRef<string | null>(null);
  const contextScope = apiContextScope();
  const facets = useWorkspaceEntityFacets(projectId, true, "", {
    includeAll: true,
    includeProperties: false,
    includeTypeCounts: false,
    refreshToken: refreshKey,
  });
  const data = useDataRecords(
    projectId,
    type,
    query,
    sort,
    refreshKey,
    direction,
  );
  const types = useMemo(
    () =>
      facets.state.status === "ready" ? facets.state.facets.entity_types : [],
    [facets.state],
  );
  const typeLabel = (name: string) =>
    types.find((item) => item.name === name)?.display_name ||
    name
      .replaceAll("_", " ")
      .replace(/\b\w/g, (letter) => letter.toUpperCase());
  useEffect(() => {
    setSelected(new Set());
    setDetail(null);
    anchor.current = null;
  }, [contextScope, projectId, type, query, sort, direction, refreshKey]);
  useEffect(() => setType(initialType), [initialType]);
  const select = (record: AssetDescriptor, event: MouseEvent) => {
    const key = `entity:${record.id}`;
    if (event.shiftKey && anchor.current) {
      const first = data.records.findIndex(
        (item) => item.id === anchor.current,
      );
      const last = data.records.findIndex((item) => item.id === record.id);
      if (first >= 0)
        setSelected(
          new Set(
            data.records
              .slice(Math.min(first, last), Math.max(first, last) + 1)
              .map((item) => `entity:${item.id}`),
          ),
        );
    } else if (event.metaKey || event.ctrlKey) {
      setSelected((previous) => {
        const next = new Set(previous);
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return next;
      });
      anchor.current = record.id;
    } else {
      setSelected(new Set([key]));
      anchor.current = record.id;
    }
  };

  const selectedId =
    selected.size === 1 ? [...selected][0].slice("entity:".length) : null;
  const open = (id: string) => openPage(entityPagePath(projectId, id));
  const treeToggle = (
    <IconAction
      size="compact"
      label={tree ? t(defineText("Collapse sidebar")) : t(defineText("Show kinds"))}
      aria-expanded={tree}
      onClick={() => setTree((value) => !value)}
    >
      {tree ? (
        <IconLayoutSidebarLeftCollapse size={16} />
      ) : (
        <IconLayoutSidebarLeftExpand size={16} />
      )}
    </IconAction>
  );
  return (
    <div
      data-tour="data-map-items"
      className="@container/data relative flex h-full min-h-0 min-w-0 flex-1 flex-col bg-background"
    >
      <Toolbar
        label={t(defineText("Item controls"))}
        density="compact"
        className="flex-nowrap"
      >
        {viewControl}
        <div className="flex min-w-0 shrink-0 items-center gap-1 [&>span]:max-w-44 [&_button]:min-w-0 [&_button]:overflow-hidden">
          {selected.size ? (
            <SelectionBar
              count={selected.size}
              onClear={() => setSelected(new Set())}
            >
              {selectedId && (
                <>
                  <IconAction
                    label={t(defineText("Open item"))}
                    size="row"
                    onClick={() => open(selectedId)}
                  >
                    <IconArrowUpRight size={18} />
                  </IconAction>
                </>
              )}
            </SelectionBar>
          ) : (
            <>
              <span className={tree ? "min-w-0 @[700px]/data:hidden" : "min-w-0"}>
                <FilterChip
                  density="compact"
                  label={t(defineText("Kind"))}
                  value={type ? typeLabel(type) : null}
                  onClear={() => setType("")}
                >
                  <DropdownMenuItem onSelect={() => setType("")}>
                    {t(defineText("All items"))}
                  </DropdownMenuItem>
                  {facets.state.status === "idle" && (
                    <DropdownMenuItem disabled>
                      {t(defineText("Loading kind filters…"))}
                    </DropdownMenuItem>
                  )}
                  {facets.state.status === "error" && (
                    <DropdownMenuItem onSelect={facets.retryFacets}>
                      {t(defineText("Retry kinds"))}
                    </DropdownMenuItem>
                  )}
                  {types.map((item) => (
                    <DropdownMenuItem
                      key={item.name}
                      onSelect={() => setType(item.name)}
                    >
                      <RecordTypeMark type={item} />
                      {typeLabel(item.name)}
                      {item.count != null && (
                        <span className="ml-auto text-muted-foreground">
                          {item.count.toLocaleString()}
                        </span>
                      )}
                    </DropdownMenuItem>
                  ))}
                </FilterChip>
              </span>
              {type && onDefinition && (
                <IconAction
                  label={t(defineText("See blueprint"))}
                  size="compact"
                  onClick={() => onDefinition(type)}
                >
                  <IconArrowUpRight size={18} />
                </IconAction>
              )}
            </>
          )}
        </div>
        <SearchField
          label={t(defineText("Search items"))}
          placeholder={t(defineText("Search items"))}
          value={query}
          onValueChange={setQuery}
          density="compact"
          className="ml-auto min-w-0 max-w-96 flex-1"
        />
        <IconAction
          size="compact"
          label={t(defineText("Item details"))}
          disabled={!selectedId}
          pressed={Boolean(detail)}
          onClick={() => setDetail(detail ? null : selectedId)}
        >
          <IconInfoCircle size={18} />
        </IconAction>
        <IconAction
          size="compact"
          label={t(defineText("Refresh items"))}
          onClick={() => setRefreshRevision((value) => value + 1)}
        >
          <IconRefresh size={18} />
        </IconAction>
        {canAdd && (
          <Button size="sm" onClick={() => setAdding(true)}>
            <IconPlus aria-hidden />
            {t(defineText("New item"))}
          </Button>
        )}
      </Toolbar>
      <div className="flex min-h-0 flex-1">
        {tree && (
          <nav
            aria-label={t(defineText("Kinds"))}
            className="hidden w-56 shrink-0 space-y-1 overflow-y-auto px-3 py-2 @[700px]/data:block"
          >
            <div className="flex items-center gap-1">
              <button
                type="button"
                aria-current={!type ? "page" : undefined}
                onClick={() => setType("")}
                className={`flex h-9 min-w-0 flex-1 items-center gap-3 rounded-full px-4 text-left text-body ${!type ? "bg-surface-selected font-medium" : "hover:bg-surface-hover"}`}
              >
                <span className="flex-1">{t(defineText("All items"))}</span>
              </button>
              {treeToggle}
            </div>
            {facets.state.status === "idle" && (
              <p
                role="status"
                className="px-4 py-2 text-caption text-muted-foreground"
              >
                {t(defineText("Loading kind filters…"))}
              </p>
            )}
            {types.map((item) => (
              <button
                key={item.name}
                type="button"
                aria-current={type === item.name ? "page" : undefined}
                onClick={() => setType(item.name)}
                className={`flex h-9 w-full items-center gap-3 rounded-full px-4 text-left text-body ${type === item.name ? "bg-surface-selected font-medium" : "hover:bg-surface-hover"}`}
              >
                <RecordTypeMark type={item} />
                <span className="min-w-0 flex-1 truncate">
                  {typeLabel(item.name)}
                </span>
                {item.count != null && (
                  <span className="text-caption text-muted-foreground">
                    {item.count.toLocaleString()}
                  </span>
                )}
              </button>
            ))}
            {facets.state.status === "error" && (
              <button
                type="button"
                className="px-4 py-2 text-sm text-destructive"
                onClick={facets.retryFacets}
              >
                {t(defineText("Retry kinds"))}
              </button>
            )}
          </nav>
        )}
        {!tree && (
          <div className="hidden shrink-0 px-1 pt-2 @[700px]/data:block">
            {treeToggle}
          </div>
        )}
        <main
          data-library-selection-surface
          className="flex min-h-0 min-w-0 flex-1 flex-col pl-3"
        >
          <DataRecordList
            {...data}
            types={types}
            sort={sort}
            direction={direction}
            onSort={(field, order) => {
              setSort(field);
              setDirection(order);
            }}
            selected={selected}
            setSelected={setSelected}
            onSelect={select}
            onOpen={(record) => open(record.id)}
            onDetails={(record) => setDetail(record.id)}
            onMore={data.loadMore}
          />
        </main>
        {adding && (
          <NewItemDialog
            projectId={projectId}
            initialKind={type}
            onKinds={onKinds}
            onClose={() => setAdding(false)}
            onCreated={() => {
              setQuery("");
              setRefreshRevision((value) => value + 1);
            }}
          />
        )}
        {detail && (
          <DataRecordInspector
            key={projectId}
            projectId={projectId}
            id={detail}
            onClose={() => setDetail(null)}
            onNavigate={setDetail}
          />
        )}
      </div>
    </div>
  );
}
