import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
} from "react";
import { toast } from "sonner";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { assetOpenPath, useOpenAsset } from "@/modules/workspace/useOpenAsset";
import { PublishAppTemplateAction } from "@/modules/app-templates/PublishAppTemplateAction";
import {
  ContextMenuItem,
  ContextMenuSeparator,
} from "@/components/ui/context-menu";
import { useAuth } from "@/providers/AuthProvider";
import { useProjectOwnerNames } from "@/modules/workspace/useProjectOwnerNames";
import type { AssetKind } from "@/modules/workspace/api";
import { useI18n } from "@/lib/i18n";
import { useIsMobile } from "@/hooks/useMediaQuery";
import { libraryApi, type LibraryItem } from "./api";
import { itemKey, selectItem } from "./selection";
import { useLibraryData } from "./useLibraryData";
import { useLibraryActions } from "./useLibraryActions";
import { useLibraryCommands } from "./useLibraryCommands";
import { useLibraryKeyboard } from "./useLibraryKeyboard";
import { useLibraryLocation } from "./useLibraryLocation";
import { SelectionTagAction } from "./InlineTagPopover";
import { LibraryOverflowMenu } from "./LibraryOverflowMenu";
import { LibraryToolbar } from "./LibraryToolbar";
import { LibraryFilters } from "./LibraryFilters";
import { LibraryJobsButton } from "./LibraryJobsButton";
import type { RowContext } from "./LibraryRow";
import { LibrarySelectionBar } from "./LibrarySelectionBar";
import { LibraryTree } from "./LibraryTree";
import { LibraryViewport } from "./LibraryViewport";
import { MyAppVersions } from "./MyAppVersions";
import { LibraryItemMenu, LibraryNewMenu } from "./LibraryItemMenu";
import { LibraryDetails } from "./LibraryDetails";
import { LibraryTransferPanel } from "./LibraryTransferPanel";
import { LibraryUploadPanel } from "./LibraryUploadPanel";
import { LibraryMoveProgress } from "./LibraryMoveProgress";
import { planFiles } from "./directoryUpload";
import { useLibraryDialogs } from "./useLibraryDialogs";
import { useLibraryDrag, type LibraryUpload } from "./useLibraryDrag";
import { useLibraryTransfer } from "./useLibraryTransfer";
import { useLibraryLayout } from "./useLibraryLayout";

export function LibraryBrowser({ projectId }: { projectId: string }) {
  const { t: i18nT } = useI18n();
  const {
    folderId,
    view,
    query,
    sort,
    direction,
    search,
    searching,
    filterState,
    setFilters,
    sortBy,
    visit,
    setSearch,
    showAllAssets,
  } = useLibraryLocation();
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const entitlements = useProjectEntitlements(projectId);
  const canWrite = entitlements.has("asset.write.content");
  const canUpload = entitlements.has("asset.upload");
  const canPublish = entitlements.has("publication.create");
  const { grid, chooseGrid, toggleGrid } = useLibraryLayout(view === "apps");
  const [comfortable, setComfortable] = useState(
    () => localStorage.getItem("lodge.library.density") === "comfortable",
  );
  // Beside the files on a wide screen; on a phone it would take half of it, so
  // it opens over them from the Folders button instead.
  const phone = useIsMobile();
  const [treeChoice, setTree] = useState<boolean | null>(null);
  const tree = treeChoice ?? !phone;
  const [details, setDetails] = useState(false);
  const [selected, setSelected] = useState(new Set<string>());
  const [focused, setFocused] = useState<string | null>(null);
  const anchor = useRef<string | null>(null);
  const [revision, setRevision] = useState(0);
  const { transfer, showTransfer, closeTransfer } =
    useLibraryTransfer(projectId);
  const [upload, setUpload] = useState<LibraryUpload | null>(null);
  const { user } = useAuth();
  const ownerName = useProjectOwnerNames(
    entitlements.has("project.member.read") ? projectId : null,
  );
  const data = useLibraryData({
    projectId,
    folderId,
    view,
    search,
    sort,
    direction,
  });
  const refreshRef = useRef(data.refresh);
  refreshRef.current = data.refresh;
  const refresh = useCallback(() => {
    refreshRef.current();
    setRevision((value) => value + 1);
  }, []);
  const clear = useCallback(() => {
    setSelected(new Set());
    anchor.current = null;
  }, []);
  const actions = useLibraryActions({
    projectId,
    folderId: data.folder?.id ?? folderId,
    refresh,
    clear,
  });
  const selection = useMemo(
    () => data.items.filter((item) => selected.has(itemKey(item))),
    [data.items, selected],
  );
  const active =
    data.items.find((item) => itemKey(item) === focused) ?? selection[0];
  useEffect(() => {
    clear();
    setFocused(null);
  }, [projectId, folderId, view, query, clear]);
  const { openAsset, openAssetInfo } = useOpenAsset();
  const itemPath = (item: LibraryItem) => {
    const target = item.shortcut ?? item;
    if (target.type === "folder")
      return `/projects/${projectId}/workspace?folder=${target.id}`;
    return assetOpenPath(target.type, projectId, target.id);
  };
  const remember = (item: LibraryItem) =>
    void libraryApi
      .recordRecent(projectId, { type: item.type, id: item.id })
      .catch((error) => toast.error(String(error)));
  // Opening shows the thing itself (a workspace, a table in its spreadsheet,
  // a document in its editor); the info page is the explicit "info" command.
  const open = (item: LibraryItem, newTab = false) => {
    const target = item.shortcut ?? item;
    if (target.type === "folder") {
      if (newTab) window.open(itemPath(item), "_blank", "noopener,noreferrer");
      else visit(target.id);
    } else
      void openAsset(
        {
          kind: target.type as AssetKind,
          id: target.id,
          project_id: projectId,
        },
        { newTab },
      );
    remember(item);
  };
  const openInfo = (item: LibraryItem) => {
    const target = item.shortcut ?? item;
    if (target.type === "folder") return;
    openAssetInfo({
      kind: target.type as AssetKind,
      id: target.id,
      project_id: projectId,
    });
    remember(item);
  };
  const { command, copy, paste, canPaste } = useLibraryCommands({
    projectId,
    folderId: data.folder?.id ?? folderId,
    selected: selection,
    canWrite,
    trash: view === "trash",
    actions,
    open,
    link: (item) => new URL(itemPath(item), window.location.origin).href,
    showDetails: () => setDetails(true),
    openInfo,
    setTransfer: showTransfer,
  });
  const chooseFiles = (directory: boolean) => {
    if (!input.current || !canWrite || upload) return;
    input.current.webkitdirectory = directory;
    input.current.multiple = true;
    input.current.click();
  };
  const dialogs = useLibraryDialogs({
    projectId,
    folderId: data.folder?.id ?? (folderId === "root" ? undefined : folderId),
    canWrite,
    trash: view === "trash",
    actions,
    refresh,
    chooseFiles,
    root,
  });
  const { dragStart, drop } = useLibraryDrag({
    projectId,
    folderId: data.folder?.id ?? folderId,
    canWrite,
    trash: view === "trash",
    selected,
    selection,
    setSelected,
    setFocused,
    actions,
    setTransfer: showTransfer,
    upload,
    setUpload,
  });
  const select = (
    item: LibraryItem,
    event: Pick<MouseEvent, "shiftKey" | "metaKey" | "ctrlKey">,
  ) => {
    const key = itemKey(item),
      next = selectItem(
        data.items,
        selected,
        anchor.current,
        key,
        event.shiftKey,
        event.metaKey || event.ctrlKey,
      );
    anchor.current = next.anchor;
    setSelected(next.selected);
    setFocused(key);
  };
  const toggleDensity = () =>
    setComfortable((value) => {
      localStorage.setItem(
        "lodge.library.density",
        value ? "compact" : "comfortable",
      );
      return !value;
    });
  useLibraryKeyboard({
    root,
    items: data.items,
    focused,
    selected,
    setFocused,
    setSelected,
    select,
    command,
    undo: () => void actions.undo(),
    redo: () => void actions.redo(),
    paste,
    copy,
    toggleGrid,
    toggleDetails: () => setDetails((value) => !value),
    toggleDensity,
    create: dialogs.create,
    help: dialogs.showHelp,
    disabled: dialogs.hasDialog,
  });
  const newMenu = (context = false) => (
    <LibraryNewMenu
      context={context}
      onFolder={() => dialogs.create("folder")}
      onUploadFolder={() => chooseFiles(true)}
      onCreate={dialogs.createAction}
    />
  );
  const itemMenu = (context = false) => (
    <LibraryItemMenu
      context={context}
      items={selection}
      trash={view === "trash"}
      canWrite={canWrite}
      canPublish={canPublish}
      onCommand={command}
      onPublish={dialogs.publish}
    />
  );
  const trash = view === "trash";
  const row: RowContext = {
    trash,
    canWrite,
    projectId,
    onTagsChanged: refresh,
    owner: (item) => {
      if (item.owner_name) return { label: item.owner_name, mine: false };
      const id = item.asset?.owner_id;
      if (!id) return null;
      const mine = id === user?.user_id;
      return {
        label:
          (mine ? user?.display_name : ownerName(id)) ??
          i18nT("Unknown person"),
        mine,
      };
    },
    command: (item, name) => command(name, [item]),
    prepareMenu: (item) => {
      const key = itemKey(item);
      if (!selected.has(key)) {
        setSelected(new Set([key]));
        anchor.current = key;
      }
      setFocused(key);
    },
    menu: itemMenu(),
  };
  return (
    <div
      ref={root}
      data-library-selection-surface
      className="@container relative flex h-full min-h-0 min-w-0"
    >
      {tree && (
        <LibraryTree
          projectId={projectId}
          folderId={folderId}
          view={view}
          revision={revision}
          overlay={phone}
          onDismiss={() => setTree(false)}
          navigate={(...args) => {
            if (phone) setTree(false);
            visit(...args);
          }}
          onDrop={drop}
          newMenu={canWrite && !trash ? newMenu() : null}
        />
      )}
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
        <LibraryToolbar
          folder={data.folder}
          view={view}
          search={query}
          searching={searching}
          onSearch={setSearch}
          grid={grid}
          onGrid={chooseGrid}
          treeOpen={tree}
          onTree={() => setTree(!tree)}
          details={details}
          onDetails={() => setDetails((value) => !value)}
          onNavigate={visit}
          onDrop={drop}
          newMenu={newMenu()}
          canWrite={canWrite && !trash}
          onUpload={
            !canWrite &&
            canUpload &&
            view === "folder" &&
            !searching &&
            data.folder &&
            !upload
              ? dialogs.openUpload
              : undefined
          }
          viewActions={
            view === "apps" && !searching ? (
              <PublishAppTemplateAction
                key={`template-${projectId}`}
                projectId={projectId}
                selectedId={
                  selection.length === 1 &&
                  selection[0].type === "app_workspace"
                    ? selection[0].id
                    : undefined
                }
              />
            ) : null
          }
          jobs={
            <LibraryJobsButton
              key={projectId}
              projectId={projectId}
              canCleanup={canWrite}
              onSelect={showTransfer}
            />
          }
          overflow={
            <LibraryOverflowMenu
              actions={actions}
              canWrite={canWrite}
              canPaste={canPaste}
              paste={paste}
              refresh={refresh}
              toggleDensity={toggleDensity}
              comfortable={comfortable}
              onAllAssets={showAllAssets}
              onHelp={dialogs.showHelp}
            />
          }
        />
        <LibrarySelectionBar
          message={actions.message}
          selection={selection}
          itemCount={data.items.length}
          loading={data.loading}
          hasMore={data.hasMore}
          canWrite={canWrite}
          trash={trash}
          menu={itemMenu()}
          tagAction={
            canWrite && !trash ? (
              <SelectionTagAction
                projectId={projectId}
                selection={selection}
                onChanged={refresh}
              />
            ) : undefined
          }
          filters={
            trash ? (
              <p className="text-meta text-muted-foreground">
                {i18nT("Items in the trash are deleted forever after 30 days.")}
              </p>
            ) : (
              <LibraryFilters
                canReadMembers={entitlements.has("project.member.read")}
                showType={view !== "apps"}
                projectId={projectId}
                state={filterState}
                onChange={setFilters}
              />
            )
          }
          grid={grid}
          sort={sort}
          direction={direction}
          onSort={sortBy}
          onClear={clear}
          onCommand={(name) => command(name)}
        />
        {data.error && (
          <div
            role="alert"
            className="max-h-28 shrink-0 overflow-auto border-b px-3 py-2 text-xs text-destructive"
          >
            {data.error}
          </div>
        )}
        {view === "folder" &&
        !searching &&
        data.folder?.kind === "personal" &&
        entitlements.has("branch.read") ? (
          <MyAppVersions projectId={projectId} revision={revision} />
        ) : null}
        <div
          aria-busy={actions.busy}
          className="flex min-h-0 min-w-0 flex-1 overflow-hidden"
        >
          <LibraryViewport
            items={data.items}
            selected={selected}
            focused={focused}
            grid={grid}
            comfortable={comfortable}
            loading={data.loading}
            loadingMore={data.loadingMore}
            loadError={Boolean(data.error)}
            hasMore={data.hasMore}
            loadMore={data.loadMore}
            select={select}
            setSelected={setSelected}
            open={open}
            context={(item) => {
              if (!selected.has(itemKey(item)))
                setSelected(new Set([itemKey(item)]));
              setFocused(itemKey(item));
            }}
            menu={itemMenu(true)}
            emptyMenu={
              canWrite && view !== "trash" ? (
                <>
                  {newMenu(true)}
                  <ContextMenuSeparator />
                  <ContextMenuItem
                    onSelect={() => paste()}
                    disabled={!canPaste}
                  >
                    {i18nT("Paste")}
                  </ContextMenuItem>
                </>
              ) : null
            }
            onDrop={drop}
            dragStart={dragStart}
            onHoverFolder={visit}
            view={view}
            searching={searching}
            sort={sort}
            direction={direction}
            onSort={sortBy}
            row={row}
          />
          {details && active && (
            <LibraryDetails
              projectId={projectId}
              item={active}
              owner={row.owner(active)}
              canWrite={canWrite}
              onAnnotationsChanged={refresh}
              onClose={() => setDetails(false)}
              onOpen={() => open(active)}
              onShare={() => actions.setDialog({ kind: "share", item: active })}
              onInfo={() => openInfo(active)}
            />
          )}
        </div>
        <LibraryMoveProgress count={actions.movingCount} />
        {transfer && (
          <LibraryTransferPanel
            key={transfer.id}
            projectId={projectId}
            job={transfer}
            onComplete={refresh}
            onClose={closeTransfer}
          />
        )}
        {upload && (
          <LibraryUploadPanel
            key={upload.id}
            projectId={projectId}
            folderId={upload.folder}
            plan={upload.plan}
            onComplete={refresh}
            onClose={() => setUpload(null)}
          />
        )}
      </div>
      <input
        ref={input}
        type="file"
        className="hidden"
        aria-label={i18nT("Choose files to upload")}
        multiple
        onChange={(event) => {
          const files = Array.from(event.target.files ?? []);
          if (files.length)
            setUpload({
              id: Date.now(),
              folder: data.folder?.id ?? folderId,
              plan: planFiles(files),
            });
          event.target.value = "";
        }}
      />
      {dialogs.rendered}
    </div>
  );
}
