import { useEffect, useRef, useState } from "react";
import { folderLabel, folderPathSegmentLabels } from "./libraryFormat";
import { useVirtualizer } from "@tanstack/react-virtual";
import { IconChevronRight, IconFolder } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { extractErrorMessage } from "@/api/response";
import { useI18n } from "@/lib/i18n";
import { libraryApi, type FolderOut, type TreeNode } from "./api";

export function LibraryFolderPicker({
  projectId,
  title,
  initialFolder = "root",
  disabledFolders = [],
  sharedOnly = false,
  onChoose,
  onClose,
}: {
  projectId: string;
  title: string;
  initialFolder?: string;
  disabledFolders?: string[];
  /** Hide My files: the destination must be visible to the project. */
  sharedOnly?: boolean;
  onChoose: (folder: FolderOut) => Promise<void>;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [folderId, setFolderId] = useState(initialFolder);
  const [folder, setFolder] = useState<FolderOut | null>(null);
  const [children, setChildren] = useState<TreeNode[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [personal, setPersonal] = useState<string | null>(null);
  const [newName, setNewName] = useState<string | null>(null);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (sharedOnly) return;
    let active = true;
    void libraryApi
      .myFiles(projectId)
      .then((mine) => {
        if (active) setPersonal(mine?.id ?? null);
      })
      .catch((cause: unknown) => {
        if (active) setError(String(cause));
      });
    return () => {
      active = false;
    };
  }, [projectId, sharedOnly]);
  const virtual = useVirtualizer({
    count: children.length,
    getScrollElement: () => list.current,
    estimateSize: () => 32,
    overscan: 5,
  });
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    setSelected(null);
    if (list.current) list.current.scrollTop = 0;
    void Promise.all([
      libraryApi.folder(projectId, folderId),
      libraryApi.tree(projectId, folderId === "root" ? undefined : folderId),
    ])
      .then(([current, nodes]) => {
        if (active) {
          setFolder(current);
          setChildren(nodes);
        }
      })
      .catch((cause) => {
        if (active) setError(String(cause));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [projectId, folderId]);
  const unavailable =
    !folder ||
    loading ||
    disabledFolders.includes(folder.id) ||
    (sharedOnly && folder.in_my_files) ||
    (folderId === "root" ? !folder.is_root : folder.id !== folderId);
  const createFolder = async () => {
    const name = newName?.trim();
    if (!folder || !name) return;
    setBusy(true);
    setError("");
    try {
      const created = await libraryApi.createFolder(projectId, folder.id, name);
      setNewName(null);
      setFolderId(created.id);
    } catch (cause) {
      setError(extractErrorMessage(cause, i18nT("Something went wrong")));
    } finally {
      setBusy(false);
    }
  };
  const choose = async () => {
    if (unavailable) return;
    setBusy(true);
    setError("");
    try {
      await onChoose(folder);
      onClose();
    } catch (cause) {
      setError(extractErrorMessage(cause, i18nT("Something went wrong")));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent className="flex h-[min(85dvh,34rem)] max-w-md flex-col gap-3 overflow-hidden">
        <DialogHeader className="shrink-0">
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {i18nT("Choose a destination folder")}
          </DialogDescription>
        </DialogHeader>
        {personal && !sharedOnly && (
          <div
            role="tablist"
            aria-label={i18nT("Destination area")}
            className="flex gap-1"
          >
            {(
              [
                ["root", i18nT("Shared files"), !folder?.in_my_files],
                [personal, i18nT("My files"), Boolean(folder?.in_my_files)],
              ] as const
            ).map(([target, label, current]) => (
              <Button
                key={target}
                role="tab"
                aria-selected={current}
                size="sm"
                variant={current ? "secondary" : "ghost"}
                onClick={() => setFolderId(target)}
                disabled={busy}
              >
                {label}
              </Button>
            ))}
          </div>
        )}
        <nav
          aria-label={i18nT("Destination path")}
          className="flex h-8 min-w-0 items-center gap-1 overflow-x-auto text-xs"
        >
          {folder?.path.segments.map((segment, index) => (
            <Button
              key={segment.id}
              size="sm"
              variant="ghost"
              onClick={() => setFolderId(segment.id)}
              disabled={busy}
            >
              {folderPathSegmentLabels(folder.path)[index]}
              <IconChevronRight size={12} />
            </Button>
          ))}
        </nav>
        <div
          ref={list}
          role="listbox"
          aria-label={i18nT("Destination folders")}
          tabIndex={0}
          aria-activedescendant={
            selected ? `destination-${selected}` : undefined
          }
          className="min-h-0 flex-1 overflow-auto border-y"
          onKeyDown={(event) => {
            if (event.key === "Enter" && selected) {
              event.preventDefault();
              setFolderId(selected);
            }
            if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
              event.preventDefault();
              const available = children.filter(
                (node) => !disabledFolders.includes(node.id),
              );
              const current = available.findIndex(
                (node) => node.id === selected,
              );
              const index =
                event.key === "Home"
                  ? 0
                  : event.key === "End"
                    ? available.length - 1
                    : Math.max(
                        0,
                        Math.min(
                          available.length - 1,
                          current + (event.key === "ArrowUp" ? -1 : 1),
                        ),
                      );
              const node = available[index];
              if (node) {
                setSelected(node.id);
                virtual.scrollToIndex(
                  children.findIndex((child) => child.id === node.id),
                  { align: "auto" },
                );
              }
            }
          }}
        >
          {loading ? (
            <p role="status" className="p-3 text-xs">
              {i18nT("Loading folders")}
            </p>
          ) : children.length ? (
            <div
              style={{ height: virtual.getTotalSize(), position: "relative" }}
            >
              {virtual.getVirtualItems().map((row) => {
                const node = children[row.index];
                return (
                  <button
                    key={node.id}
                    type="button"
                    role="option"
                    id={`destination-${node.id}`}
                    style={{
                      position: "absolute",
                      top: 0,
                      left: 0,
                      transform: `translateY(${row.start}px)`,
                    }}
                    aria-selected={selected === node.id}
                    disabled={disabledFolders.includes(node.id) || busy}
                    className={`flex h-8 w-full items-center gap-2 px-2 text-left text-xs focus-visible:ring-1 ${selected === node.id ? "bg-surface-selected" : "hover:bg-surface-hover"}`}
                    onClick={() => setSelected(node.id)}
                    onDoubleClick={() => setFolderId(node.id)}
                  >
                    <IconFolder size={14} />
                    <span className="min-w-0 flex-1 truncate">
                      {folderLabel(node.kind, node.name)}
                    </span>
                    <IconChevronRight size={12} />
                  </button>
                );
              })}
            </div>
          ) : (
            <p className="p-3 text-xs text-muted-foreground">
              {i18nT("No subfolders")}
            </p>
          )}
        </div>
        {newName === null ? (
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                if (selected) setFolderId(selected);
              }}
              disabled={busy || !selected}
            >
              {i18nT("Open folder")}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setNewName("")}
              disabled={busy || loading || !folder}
            >
              {i18nT("New folder")}
            </Button>
          </div>
        ) : (
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              // The picker opens from inside create forms, and React
              // bubbles submit through the portal to them.
              event.preventDefault();
              event.stopPropagation();

              void createFolder();
            }}
          >
            <Input
              autoFocus
              aria-label={i18nT("New folder name")}
              placeholder={i18nT("Folder name")}
              value={newName}
              maxLength={255}
              onChange={(event) => setNewName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  setNewName(null);
                }
              }}
              disabled={busy}
              className="h-8 text-xs"
            />
            <Button type="submit" size="sm" disabled={busy || !newName.trim()}>
              {i18nT("Create folder")}
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setNewName(null)}
              disabled={busy}
            >
              {i18nT("Cancel")}
            </Button>
          </form>
        )}
        {error && (
          <p role="alert" className="text-xs text-destructive">
            {error}
          </p>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>
            {i18nT("Cancel")}
          </Button>
          <Button onClick={() => void choose()} disabled={busy || unavailable}>
            {busy ? i18nT("Saving") : i18nT("Choose this folder")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
