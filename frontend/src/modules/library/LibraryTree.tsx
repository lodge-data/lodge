import {
  IconApps,
  IconChevronDown,
  IconChevronRight,
  IconFolder,
  IconFolderFilled,
  IconHistory,
  IconPlus,
  IconStar,
  IconTrash,
  IconUserCircle,
  IconUsers,
} from "@tabler/icons-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { CREATE_FAB_CLASS } from "@/components/ui/create-fab";
import { MENU_WIDTH } from "@/components/ui/menu-kit";
import { useI18n } from "@/lib/i18n";
import { Skeleton } from "@/components/ui/skeleton";
import { libraryApi, type TreeNode } from "./api";
import { folderLabel } from "./libraryFormat";
import { isRefusal, type LibraryView } from "./useLibraryData";

export function LibraryTree({
  projectId,
  folderId,
  view,
  revision,
  navigate,
  overlay = false,
  onDismiss,
  onDrop,
  newMenu,
}: {
  projectId: string;
  folderId: string;
  view: LibraryView;
  revision: number;
  navigate: (folder: string, view?: LibraryView) => void;
  /** Drawn over the files instead of beside them. */
  overlay?: boolean;
  onDismiss?: () => void;
  onDrop: (event: React.DragEvent, folder: string) => void;
  /** Present when the person can create in the current folder. */
  newMenu: ReactNode | null;
}) {
  const { t: i18nT } = useI18n();
  const [nodes, setNodes] = useState<Record<string, TreeNode[]>>({});
  const [expanded, setExpanded] = useState(new Set(["root"]));
  const [error, setError] = useState("");
  // The person's own folder; absent (null) for callers that are not people,
  // unknown (undefined) while it loads.
  const [personal, setPersonal] = useState<string | null | undefined>(
    undefined,
  );
  const pending = useRef(new Set<string>());
  const hover = useRef<ReturnType<typeof setTimeout> | null>(null);
  const epoch = useRef(0);
  // The revision each loaded folder was read at. A write bumps the revision,
  // and open folders are re-read in place, so the tree keeps its shape
  // instead of collapsing and reloading. Closed folders refresh on reopen.
  const readAt = useRef(new Map<string, number>());
  // Results from another project's epoch are dropped.
  const loadNode = useCallback(
    (id: string, current: number, at: number) =>
      void libraryApi
        .tree(projectId, id === "root" ? undefined : id)
        .then((children) => {
          if (epoch.current !== current) return;
          readAt.current.set(id, at);
          setNodes((previous) => ({ ...previous, [id]: children }));
        })
        .catch((cause: unknown) => {
          if (epoch.current !== current) return;
          setError(String(cause));
          if (!isRefusal(cause)) return;
          readAt.current.delete(id);
          setNodes((previous) => {
            if (!(id in previous)) return previous;
            const rest = { ...previous };
            delete rest[id];
            return rest;
          });
        })
        .finally(() => {
          if (epoch.current === current) pending.current.delete(id);
        }),
    [projectId],
  );
  useEffect(() => {
    epoch.current++;
    setNodes({});
    setError("");
    pending.current.clear();
    readAt.current.clear();
  }, [projectId]);
  useEffect(() => setError(""), [revision]);
  useEffect(
    () => () => {
      if (hover.current) clearTimeout(hover.current);
    },
    [],
  );
  useEffect(() => {
    let live = true;
    setPersonal(undefined);
    void libraryApi
      .myFiles(projectId)
      .then((folder) => {
        if (live) setPersonal(folder?.id ?? null);
      })
      .catch((cause: unknown) => {
        if (!live) return;
        setPersonal(null);
        setError(String(cause));
      });
    return () => {
      live = false;
    };
  }, [projectId]);
  useEffect(() => {
    const current = epoch.current;
    for (const id of expanded) {
      const fresh = nodes[id] && readAt.current.get(id) === revision;
      if (fresh || pending.current.has(id)) continue;
      pending.current.add(id);
      loadNode(id, current, revision);
    }
  }, [projectId, nodes, expanded, revision, loadNode]);
  const toggle = (id: string) =>
    setExpanded((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const branch = (
    id: string,
    name: string,
    depth: number,
    hasChildren: boolean,
    RootIcon: typeof IconFolderFilled = IconFolderFilled,
  ): React.ReactNode => (
    <div
      key={id}
      role="treeitem"
      aria-expanded={hasChildren ? expanded.has(id) : undefined}
      aria-selected={view === "folder" && folderId === id}
    >
      <div
        className={`mx-3 flex h-8 min-w-0 items-center rounded-full transition-colors data-[drop=true]:selection-drop ${view === "folder" && folderId === id ? "bg-surface-active font-medium text-foreground" : "hover:bg-surface-hover"}`}
        style={{ paddingLeft: depth * 14 + 4 }}
        onDragOver={(event) => {
          event.preventDefault();
          event.currentTarget.dataset.drop = "true";
          if (hasChildren && !expanded.has(id) && !hover.current)
            hover.current = setTimeout(() => {
              setExpanded((old) => new Set([...old, id]));
              hover.current = null;
            }, 650);
        }}
        onDragLeave={(event) => {
          delete event.currentTarget.dataset.drop;
          if (hover.current) {
            clearTimeout(hover.current);
            hover.current = null;
          }
        }}
        onDrop={(event) => {
          delete event.currentTarget.dataset.drop;
          onDrop(event, id);
        }}
      >
        <button
          className="grid size-6 shrink-0 place-items-center rounded-full text-muted-foreground hover:bg-foreground/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          aria-label={
            expanded.has(id)
              ? i18nT("Collapse {name}", { name })
              : i18nT("Expand {name}", { name })
          }
          onClick={() => toggle(id)}
          disabled={!hasChildren}
        >
          {hasChildren &&
            (expanded.has(id) ? (
              <IconChevronDown size={12} />
            ) : (
              <IconChevronRight size={12} />
            ))}
        </button>
        <button
          className="flex h-full min-w-0 flex-1 items-center gap-3 rounded-full pr-3 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          data-tour={id === personal ? "my-files" : undefined}
          onClick={() => navigate(id)}
        >
          {depth === 0 ? (
            <RootIcon size={18} className="shrink-0" />
          ) : (
            <IconFolder size={18} className="shrink-0" />
          )}
          <span className="truncate">{name}</span>
        </button>
      </div>
      {depth === 0 && expanded.has(id) && (
        <div role="group">
          <button
            type="button"
            aria-current={
              view === "apps" && folderId === id ? "page" : undefined
            }
            className={`mx-3 flex h-8 w-[calc(100%-1.5rem)] items-center gap-3 rounded-full pl-[48px] pr-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${view === "apps" && folderId === id ? "bg-surface-active font-medium text-primary" : "hover:bg-surface-hover"}`}
            onClick={() => navigate(id, "apps")}
          >
            <IconApps size={18} />
            {i18nT("Apps")}
          </button>
        </div>
      )}
      {expanded.has(id) && (
        <div role="group">
          {nodes[id]?.map((node) =>
            branch(
              node.id,
              folderLabel(node.kind, node.name),
              depth + 1,
              node.has_children,
            ),
          )}
        </div>
      )}
    </div>
  );
  return (
    <>
    {overlay && (
      <div
        aria-hidden
        data-library-tree-backdrop
        onClick={onDismiss}
        className="absolute inset-0 z-20 bg-black/40"
      />
    )}
    <div
      onKeyDown={(event) => {
        if (overlay && event.key === "Escape") onDismiss?.();
      }}
      className={
        overlay
          ? "absolute inset-y-0 left-0 z-20 flex w-64 max-w-[85%] flex-col border-r border-border bg-background shadow-xl"
          : "flex w-60 min-w-40 shrink-0 flex-col @max-[700px]:w-48"
      }
    >
      {newMenu !== null && (
        <div className="px-3 pb-3 pt-3">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                data-library-new
                className={CREATE_FAB_CLASS}
              >
                <IconPlus size={22} />
                {i18nT("New")}
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className={MENU_WIDTH}>
              {newMenu}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      )}
      <nav
        aria-label={i18nT("Library folders")}
        data-library-tree
        className={`min-h-0 flex-1 overflow-auto pb-3 text-sm ${newMenu === null ? "pt-3" : ""}`}
      >
        <div role="tree" aria-label={i18nT("Folders")} className="py-1">
          {branch("root", i18nT("Shared files"), 0, true)}
          {personal === undefined ? (
            // Holds the row so the tree does not shift when it arrives.
            <div className="mx-3 flex h-8 items-center gap-3 pl-[28px]">
              <Skeleton className="size-[18px] rounded" />
              <Skeleton className="h-3 w-16 rounded" />
            </div>
          ) : (
            personal &&
            branch(personal, i18nT("My files"), 0, true, IconUserCircle)
          )}
        </div>
        <div className="mt-2 space-y-0.5 py-1">
          {(
            [
              ["shared", i18nT("Shared with me"), IconUsers],
              ["recent", i18nT("Recent"), IconHistory],
              ["starred", i18nT("Starred"), IconStar],
              ["trash", i18nT("Trash"), IconTrash],
            ] as const
          ).map(([kind, label, Icon]) => (
            <button
              key={kind}
              type="button"
              aria-current={view === kind ? "page" : undefined}
              className={`mx-3 flex h-8 w-[calc(100%-1.5rem)] items-center gap-3 rounded-full pl-[34px] pr-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring ${view === kind ? "bg-surface-active font-medium text-primary" : "hover:bg-surface-hover"}`}
              onClick={() => navigate("root", kind)}
            >
              <Icon size={18} />
              {label}
            </button>
          ))}
        </div>
        {error && (
          <p role="alert" className="p-3 text-xs text-destructive">
            {error}
          </p>
        )}
      </nav>
    </div>
    </>
  );
}
