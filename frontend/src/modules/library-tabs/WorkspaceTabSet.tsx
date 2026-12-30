import { OntologyStudioLoadingSkeleton } from "@/modules/ontology-studio/OntologyStudioLoadingSkeleton";
import { defineSourceText } from "@/lib/i18n";
import { useHasLeft } from "@/hooks/useHasLeft";
import { useLatest } from "@/hooks/useLatest";
import {
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useMemo,
  useState,
} from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import {
  WorkspacePanel,
  type WorkspacePanelProps,
} from "@/modules/research-agent/WorkspacePanel";
import { ManifestProvider } from "@/providers/ManifestProvider";
import {
  assetPageTab,
  isLibraryPage,
  newLibraryPage,
  pageRequestUrl,
  readActiveAssetPage,
  readAssetPages,
  replaceAssetPage,
  writeActiveAssetPage,
} from "./assetPagePaths";
import { restoreTabSelection } from "./restoreTabSelection";
import { LazyAssetPageRouter } from "./workbenchChunks";
import { useAssetTabsScope } from "./useAssetTabsScope";
import { libraryHref, type AssetPageTab } from "./assetPageRoutes";
import { workspaceLink } from "./workspaceLink";
import { WorkspacePageNavigation } from "./WorkspacePageNavigation";
import type { WorkspaceKind } from "@/hooks/useWorkspaceTabs";

/** A page that only finds or creates its asset's surface, then moves on. */
function isRedirectPage(page: AssetPageTab): boolean {
  return /\/(open|pick)$/.test(page.href.split(/[?#]/)[0]);
}

export interface PageTabState {
  hasPages: boolean;
  active: AssetPageTab | null;
}
interface TabSetProps extends Omit<
  WorkspacePanelProps,
  "pageTabs" | "activePageId" | "renderPage" | "onOpenLibrary"
> {
  libraryRequested: boolean;
  /** Start on the Library because the workbench restored nothing else. */
  fallbackToLibrary?: boolean;
  onPageState: (state: PageTabState) => void;
  openWorkspace: (
    kind: WorkspaceKind,
    id: string,
    data?: Record<string, unknown>,
  ) => Promise<void>;
}
export function WorkspaceTabSet(props: TabSetProps) {
  const { scope, storageKey } = useAssetTabsScope(
    props.projectId,
    props.conversationId,
  );
  return props.projectId ? (
    <ScopedTabSet
      key={scope}
      {...props}
      projectId={props.projectId}
      storageKey={storageKey}
    />
  ) : (
    <WorkspacePanel {...props} />
  );
}
function ScopedTabSet({
  storageKey,
  ...props
}: TabSetProps & { projectId: string; storageKey: string }) {
  const navigate = useNavigate();
  const locationRef = useLatest(useLocation());
  const hasLeft = useHasLeft();
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedPage = searchParams.get("page") ?? "";
  const {
    onPageState,
    libraryRequested,
    activeTabId,
    openWorkspace,
    projectId,
    conversationId,
    onClosePicker,
  } = props;
  const libraryIntentRef = useLatest(libraryRequested);
  const hasWorkspaces = props.tabs.length > 0;
  const library = useMemo(
    () => assetPageTab(libraryHref(props.projectId), props.projectId)!,
    [props.projectId],
  );
  // The URL's page request belongs to this tab set only once its
  // conversation has hydrated; until then it waits (see the effect below).
  const requestOwned =
    !searchParams.get("conversation") ||
    searchParams.get("conversation") === conversationId;
  const [initial] = useState(() => {
    const requestUrl = requestOwned ? pageRequestUrl(requestedPage) : null;
    const restored = restoreTabSelection({
      stored: conversationId ? readAssetPages(storageKey, projectId) : [],
      storedActive: conversationId
        ? readActiveAssetPage(storageKey)
        : undefined,
      requested: requestUrl && assetPageTab(requestedPage, projectId),
      library,
      hasWorkspaceTabs: props.tabs.length > 0,
      libraryRequested,
      openingWorkspace: Boolean(props.openingWorkspace),
      fallbackToLibrary: Boolean(props.fallbackToLibrary),
    });
    return {
      ...restored,
      workspace: requestUrl ? workspaceLink(requestUrl, projectId) : null,
    };
  });
  const [pages, setPages] = useState(initial.pages);
  const pagesRef = useLatest(pages);
  const [activePageId, setActivePageId] = useState(initial.activePageId);
  const [pendingWorkspace, setPendingWorkspace] = useState<{
    kind: WorkspaceKind;
    id: string;
  } | null>(initial.workspace);
  const [order, setOrder] = useState<string[]>([]);
  const [redirects, setRedirects] = useState<
    Record<string, { kind: WorkspaceKind; id: string }>
  >({});
  const replacements = new Map(
    Object.entries(redirects).flatMap(([id, target]) => {
      const tab = props.tabs.find(
        (tab) =>
          tab.workspaceKind === target.kind && tab.workspaceId === target.id,
      );
      return tab ? [[id, tab.tabId] as const] : [];
    }),
  );
  const visiblePages = pages.filter((page) => !replacements.has(page.tabId));
  const visibleActivePageId =
    activePageId && replacements.has(activePageId) ? null : activePageId;
  const active =
    visiblePages.find((page) => page.tabId === visibleActivePageId) ?? null;
  const state = useMemo(
    () => ({ hasPages: pages.length > 0, active }),
    [active, pages.length],
  );
  useEffect(() => onPageState(state), [onPageState, state]);
  useEffect(() => {
    if (!conversationId) return;
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(pages));
    } catch (error) {
      console.warn("Could not persist asset tabs", error);
    }
  }, [conversationId, pages, storageKey]);
  const activePageTabId = active?.tabId ?? null;
  useEffect(() => {
    if (conversationId) writeActiveAssetPage(storageKey, activePageTabId);
  }, [activePageTabId, conversationId, storageKey]);
  const openPage = useCallback((page: AssetPageTab, activate = true) => {
    setPages((previous) =>
      previous.some((p) => p.tabId === page.tabId)
        ? previous.map((p) =>
            p.tabId === page.tabId && p.href !== page.href
              ? { ...page, label: p.label }
              : p,
          )
        : [...previous, page],
    );
    if (activate) setActivePageId(page.tabId);
  }, []);
  const openLibrary = useCallback(
    (activate = true, create = false) => {
      const existing = pagesRef.current.find((page) =>
        isLibraryPage(page, projectId),
      );
      const target = create ? newLibraryPage(library) : (existing ?? library);
      setPages((previous) =>
        previous.some((page) => page.tabId === target.tabId)
          ? previous
          : [...previous, target],
      );
      if (activate) setActivePageId(target.tabId);
    },
    [library, pagesRef, projectId],
  );
  useEffect(() => {
    if (libraryRequested) openLibrary();
  }, [openLibrary, libraryRequested]);
  useEffect(() => {
    if (hasWorkspaces) openLibrary(false);
  }, [openLibrary, hasWorkspaces]); // A new workspace set starts with Library available.
  // A server tab change selects a workspace, not a hidden page. The active
  // tab this set mounted with is part of the restored selection, so only a
  // later change counts.
  const mountedActiveTabId = useRef(activeTabId);
  useEffect(() => {
    if (mountedActiveTabId.current === activeTabId) return;
    mountedActiveTabId.current = activeTabId;
    if (!libraryIntentRef.current && activeTabId) setActivePageId(null);
  }, [activeTabId, libraryIntentRef]);
  const openHref = useCallback(
    (
      href: string,
      source?: AssetPageTab,
      replace = false,
      state?: unknown,
    ) => {
      const url = new URL(href, window.location.origin);
      const workspace = workspaceLink(url, projectId);
      if (workspace) {
        setPendingWorkspace(workspace);
        if (source && isRedirectPage(source))
          setRedirects((previous) => ({
            ...previous,
            [source.tabId]: { kind: workspace.kind, id: workspace.id },
          }));
        void openWorkspace(workspace.kind, workspace.id, workspace.data)
          .then(() => {
            if (!live.current) return;
            setActivePageId(null);
            if ((url.hash || url.search) && !hasLeft()) {
              const params = new URLSearchParams(locationRef.current.search);
              for (const [name, value] of url.searchParams) {
                if (
                  !["conversation", "workspace_kind", "workspace_id"].includes(
                    name,
                  )
                )
                  params.set(name, value);
              }
              params.delete("workspace_kind");
              params.delete("workspace_id");
              params.delete("library");
              if (conversationId) params.set("conversation", conversationId);
              navigate(`/projects/${projectId}/research?${params}${url.hash}`, {
                replace: true,
              });
            }
            if (source && isRedirectPage(source)) {
              setPages((previous) =>
                previous.filter((page) => page.tabId !== source.tabId),
              );
            }
          })
          .catch((error) => {
            if (!live.current) return;
            if (source)
              setRedirects((previous) =>
                Object.fromEntries(
                  Object.entries(previous).filter(
                    ([id]) => id !== source.tabId,
                  ),
                ),
              );
            toast.error(
              error instanceof Error
                ? error.message
                : defineSourceText("Could not open workspace"),
            );
          })
          .finally(() => {
            if (live.current)
              setPendingWorkspace((current) =>
                current === workspace ? null : current,
              );
          });
        return;
      }
      const page = assetPageTab(href, projectId);
      if (!page) {
        navigate(href, { state });
        return;
      }
      // Folder, search and filter navigation belongs to this Library tab.
      if (
        source &&
        isLibraryPage(source, projectId) &&
        isLibraryPage(page, projectId)
      ) {
        setPages((previous) =>
          previous.map((item) =>
            item.tabId === source.tabId ? { ...item, href: page.href } : item,
          ),
        );
        return;
      }
      // A page that replaces itself (a record read on a branch that holds it
      // under another id) and a redirect page that lands on another page (a
      // view-as session shows a document's own page instead of creating its
      // workspace) give their tab slot to that page.
      if (source && (replace || isRedirectPage(source))) {
        setPages((previous) => replaceAssetPage(previous, source.tabId, page));
        setOrder((previous) =>
          previous.includes(page.tabId)
            ? previous
            : previous.map((id) => (id === source.tabId ? page.tabId : id)),
        );
      }
      openPage(page, !source || source.tabId === activePageId);
    },
    [
      activePageId,
      hasLeft,
      locationRef,
      conversationId,
      navigate,
      openPage,
      openWorkspace,
      projectId,
    ],
  );
  useEffect(() => {
    if (!requestOwned || hasLeft()) return;
    const url = pageRequestUrl(requestedPage);
    if (
      !url ||
      (!assetPageTab(requestedPage, projectId) &&
        !workspaceLink(url, projectId))
    )
      return;
    openHref(requestedPage);
    onClosePicker();
    setSearchParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.delete("page");
        return next;
      },
      { replace: true },
    );
  }, [
    hasLeft,
    requestedPage,
    requestOwned,
    projectId,
    openHref,
    onClosePicker,
    setSearchParams,
  ]);
  useEffect(() => {
    // Value menus are portalled outside this tabset. Accept their ordinary
    // source-link clicks here; modified clicks keep the browser's behavior.
    const openSource = (event: MouseEvent) => {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      )
        return;
      const link =
        event.target instanceof Element
          ? event.target.closest<HTMLAnchorElement>("a[data-lodge-source-link]")
          : null;
      if (!link) return;
      let url: URL;
      try {
        url = new URL(link.href);
      } catch {
        return;
      }
      if (!workspaceLink(url, projectId) && !assetPageTab(url.href, projectId))
        return;
      event.preventDefault();
      openHref(url.pathname + url.search + url.hash);
    };
    document.addEventListener("click", openSource, true);
    return () => document.removeEventListener("click", openSource, true);
  }, [openHref, projectId]);
  const close = (id: string) => {
    const page = pages.find((page) => page.tabId === id);
    if (!page) {
      if (id === activeTabId && !activePageId && props.tabs.length === 1)
        setActivePageId(pages[0]?.tabId ?? null);
      props.onCloseTab(id);
      return;
    }
    const remaining = pages.filter((page) => page.tabId !== id);
    setPages(remaining);
    if (id === activePageId)
      setActivePageId(
        remaining.find((page) => isLibraryPage(page, projectId))?.tabId ??
          remaining[0]?.tabId ??
          null,
      );
  };
  const allIds = [
    ...visiblePages.map((page) => page.tabId),
    ...props.tabs.map((tab) => tab.tabId),
  ];
  const priorOrder = order.map((id) => replacements.get(id) ?? id);
  const ordered = [
    ...new Set([
      ...(!priorOrder.includes(library.tabId) && allIds.includes(library.tabId)
        ? [library.tabId]
        : []),
      ...priorOrder.filter((id) => allIds.includes(id)),
      ...allIds.filter((id) => !priorOrder.includes(id)),
    ]),
  ];
  const orderKey = ordered.join("|");
  useLayoutEffect(() => {
    setOrder((previous) =>
      previous.join("|") === orderKey
        ? previous
        : orderKey.split("|").filter(Boolean),
    );
    setRedirects((previous) => {
      const remaining = Object.entries(previous).filter(([id]) =>
        pages.some((page) => page.tabId === id),
      );
      return remaining.length === Object.keys(previous).length
        ? previous
        : Object.fromEntries(remaining);
    });
  }, [orderKey, pages]);
  return (
    <ManifestProvider>
      <WorkspacePageNavigation.Provider value={openHref}>
        <WorkspacePanel
          {...props}
          openingWorkspace={props.openingWorkspace || Boolean(pendingWorkspace)}
          openingContent={
            (pendingWorkspace?.kind ?? searchParams.get("workspace_kind")) ===
            "ontology" ? (
              <OntologyStudioLoadingSkeleton
                workspaceId={
                  pendingWorkspace?.id ?? searchParams.get("workspace_id") ?? ""
                }
              />
            ) : undefined
          }
          pageTabs={visiblePages}
          activePageId={visibleActivePageId}
          tabOrder={ordered}
          onOpenLibrary={() => {
            props.onClosePicker();
            if (conversationId) openLibrary(true, true);
            else
              setSearchParams((previous) => {
                const next = new URLSearchParams(previous);
                next.set("library", "1");
                return next;
              });
          }}
          onLauncherOpen={(type, data) => {
            setActivePageId(null);
            props.onLauncherOpen(type, data);
          }}
          onSelectTab={(id) => {
            if (pages.some((page) => page.tabId === id)) setActivePageId(id);
            else {
              setActivePageId(null);
              props.onSelectTab(id);
            }
          }}
          onCloseTab={close}
          onReorderTabs={(ids) => {
            setOrder(ids);
            props.onReorderTabs(
              ids.filter((id) => props.tabs.some((tab) => tab.tabId === id)),
            );
          }}
          renderPage={(page) => (
            <Suspense fallback={<div aria-busy="true" />}>
              <LazyAssetPageRouter
                page={page}
                onNavigate={(href, replace, state) =>
                  openHref(href, page, replace, state)
                }
                onBack={() => openLibrary()}
                setTitle={(title) =>
                  setPages((previous) =>
                    previous.some(
                      (p) => p.tabId === page.tabId && p.label !== title,
                    )
                      ? previous.map((p) =>
                          p.tabId === page.tabId ? { ...p, label: title } : p,
                        )
                      : previous,
                  )
                }
              />
            </Suspense>
          )}
        />
      </WorkspacePageNavigation.Provider>
    </ManifestProvider>
  );
}
