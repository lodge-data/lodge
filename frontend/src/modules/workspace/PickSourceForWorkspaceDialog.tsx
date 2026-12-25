/**
 * Source-asset picker for every source-bound workspace kind.
 *
 * Some workspaces cannot be minted blank: a spreadsheet seeds from a
 * DataTable, and a Video workspace is bound to a Video (the backend
 * registry marks the kind ``creatable=False`` and keeps exactly one
 * workspace per Video per branch). For those kinds "new" means "pick
 * the source", which is what this dialog is.
 *
 * Adding another source-bound kind is one entry in
 * ``WORKSPACE_TARGETS`` plus one in ``SourceBoundWorkspaceKind`` —
 * both surfaces (the Library "+ New" dropdown and the chat-pane
 * workspace picker) pick it up through ``CREATE_REGISTRY``.
 */

import { useEffect, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { apiFetch } from "@/api/client";
import {
  createSpreadsheetWorkspace,
  type SpreadsheetWorkspace,
} from "@/modules/spreadsheet/api";
import { listVideos, openVideoWorkspace } from "@/modules/video/api";
import { formatVideoDuration } from "@/modules/video/format";
import type { SourceBoundWorkspaceKind } from "@/modules/workspace/projectWorkspaceCreateActions";
import { CreateDestinationField } from "@/modules/library/CreateDestinationField";
import { useCreateDestination } from "@/modules/library/createDestination";
import { useLibraryCreateActivity } from "@/modules/library/createActivity";
import { ASSET_KIND_LOGOS } from "./runtimeLogos";
import {
  defineSourceText,
  defineText,
  formatNumber,
  getActiveLocale,
  useI18n,
} from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";
import type { TablerIcon } from "@tabler/icons-react";

/** One selectable source asset. ``detail`` is the trailing metadata
 *  the target chooses to show: a descriptor when it needs translating
 *  ("1,234 rows"), a plain string when it is already formatted (a
 *  runtime like "1:21"). */
interface SourceRow {
  id: string;
  label: string;
  detail?: LocalizedText | null;
}

interface DataTableRow {
  id: string;
  display_name: string;
  row_count?: number | null;
}

interface TargetSpec {
  /** Dialog title, e.g. "New spreadsheet". */
  title: LocalizedText;
  description: LocalizedText;
  /** Label over the source list, e.g. "Source data table". */
  sourceLabel: LocalizedText;
  /** Shown when the project has no source assets of this kind yet. */
  emptyMessage: LocalizedText;
  /** Mark drawn beside each row — the SOURCE asset's kind, not the
   *  workspace's. */
  sourceIcon: TablerIcon;
  /** Submit button, idle and in flight. */
  submitLabel: LocalizedText;
  /** Absent when the workspace takes its name from the source, as a
   *  Video workspace does. */
  nameField?: {
    label: LocalizedText;
    placeholder: LocalizedText;
    defaultName: LocalizedText;
  };
  list: (projectId: string, signal: AbortSignal) => Promise<SourceRow[]>;
  /** Creates the workspace, or returns the one the source already has,
   *  and yields the id to open. */
  resolve: (args: {
    projectId: string;
    sourceId: string;
    name: string;
    folderId?: string;
  }) => Promise<{ id: string }>;
  /** Where the Library navigates once the workspace is in hand. */
  redirectPath: (projectId: string, workspaceId: string) => string;
}

const WORKSPACE_TARGETS: Record<SourceBoundWorkspaceKind, TargetSpec> = {
  spreadsheet: {
    title: defineText("New spreadsheet"),
    description: defineText(
      "Spreadsheets seed from a Data Table. Pick a source — the workbook opens with that table's columns and rows.",
    ),
    sourceLabel: defineText("Source data table"),
    emptyMessage: defineText(
      'No data tables in this project yet. Upload a CSV first via the "+ New" menu.',
    ),
    sourceIcon: ASSET_KIND_LOGOS.datatable,
    submitLabel: defineText("Create"),
    nameField: {
      label: defineText("Spreadsheet name"),
      placeholder: defineText("Defaults to the source table name"),
      defaultName: defineText("Untitled spreadsheet"),
    },
    list: async (projectId, signal) => {
      const rows = await apiFetch<DataTableRow[]>(
        `/tables?project_id=${projectId}`,
        { signal },
      );
      return rows.map((row) => ({
        id: row.id,
        label: row.display_name,
        detail:
          typeof row.row_count === "number"
            ? defineText("{value0} rows", {
                value0: formatNumber(row.row_count, getActiveLocale()),
              })
            : null,
      }));
    },
    resolve: async ({ projectId, name, sourceId, folderId }) => {
      const ws: SpreadsheetWorkspace = await createSpreadsheetWorkspace(
        {
          project_id: projectId,
          name,
          data_source_kind: "datatable",
          data_source_id: sourceId,
        },
        folderId,
      );
      return { id: ws.id };
    },
    redirectPath: (projectId, workspaceId) =>
      `/projects/${projectId}/spreadsheet/${workspaceId}`,
  },
  video: {
    title: defineText("Open a video workspace"),
    description: defineText(
      "A video workspace works on one video: transcript, markers, and snapshots all hang off it. Pick the video to open. Each video keeps a single workspace, so picking one you have worked on reopens it.",
    ),
    sourceLabel: defineText("Source video"),
    emptyMessage: defineText(
      'No videos in this project yet. Upload a video file with "+ New → Upload files", then open that file and promote it to a video.',
    ),
    sourceIcon: ASSET_KIND_LOGOS.video,
    submitLabel: defineText("Open"),
    list: async (projectId, signal) => {
      const rows = await listVideos(projectId, { signal });
      return rows.map((video) => ({
        id: video.id,
        label: video.name,
        detail: formatVideoDuration(video.duration_seconds, ""),
      }));
    },
    resolve: async ({ projectId, sourceId, folderId }) =>
      openVideoWorkspace(projectId, sourceId, folderId),
    redirectPath: (projectId, workspaceId) =>
      `/projects/${projectId}/video-workspaces/${workspaceId}`,
  },
};

interface PickSourceForWorkspaceDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  /** The folder being browsed; the new workspace lands there unless changed. */
  folderId?: string;
  /** Which workspace kind to open after the user picks a source. */
  targetKind: SourceBoundWorkspaceKind;
  /** Receives the workspace id once it is created or reopened, plus
   *  the route that opens it full-page — so the caller doesn't have to
   *  import this module (and its per-kind clients) just to route. */
  onResolved: (workspaceId: string, openPath: string) => void;
}

export function PickSourceForWorkspaceDialog({
  open,
  onOpenChange,
  projectId,
  folderId,
  targetKind,
  onResolved,
}: PickSourceForWorkspaceDialogProps) {
  const { t: i18nT } = useI18n();
  const createActivity = useLibraryCreateActivity();

  const target = WORKSPACE_TARGETS[targetKind];
  const SourceIcon = target.sourceIcon;
  const destination = useCreateDestination(projectId, folderId);

  const [rows, setRows] = useState<SourceRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pickedId, setPickedId] = useState<string | null>(null);
  const [name, setName] = useState("");
  // Tracks whether we've auto-filled the name field for the current
  // dialog open. Once the user picks a source we default the name
  // once; clearing the field afterward must NOT trigger a re-fill,
  // so we gate on this ref instead of a stale ``name`` dep.
  const nameAutoFilledRef = useRef(false);

  useEffect(() => {
    if (!open) {
      setPickedId(null);
      setName("");
      nameAutoFilledRef.current = false;
      return;
    }
    const controller = new AbortController();
    let cancelled = false;
    setRows(null);
    setError(null);
    target
      .list(projectId, controller.signal)
      .then((next) => {
        if (cancelled) return;
        setRows(next);
      })
      .catch((err: unknown) => {
        if (
          cancelled ||
          (err as { name?: string } | null)?.name === "AbortError"
        )
          return;
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to list sources"),
        );
        setRows([]);
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [open, projectId, target]);

  // First time the user picks a source, default the workspace name to
  // the source's own name. After that the user owns the name field —
  // clearing it back to empty does not re-default.
  useEffect(() => {
    if (!pickedId || !rows || nameAutoFilledRef.current) return;
    const picked = rows.find((row) => row.id === pickedId);
    if (picked) {
      setName(picked.label);
      nameAutoFilledRef.current = true;
    }
  }, [pickedId, rows]);

  const submit = () => {
    if (!pickedId) {
      toast.error(i18nT("Pick a source first"));
      return;
    }
    const fallbackName =
      rows?.find((row) => row.id === pickedId)?.label ??
      defineSourceText("Untitled");
    const trimmed =
      name.trim() ||
      (target.nameField ? i18nT(target.nameField.defaultName) : fallbackName);
    const folderId = destination.folder?.id;
    if (!folderId) return;
    onOpenChange(false);
    createActivity(trimmed, async () => {
      const resolved = await target.resolve({
        projectId,
        name: trimmed,
        sourceId: pickedId,
        folderId,
      });
      return () =>
        onResolved(resolved.id, target.redirectPath(projectId, resolved.id));
    });
  };

  let sourceList: ReactNode;
  if (rows === null) {
    sourceList = (
      <div className="flex flex-col gap-1.5">
        <Skeleton className="h-9" />
        <Skeleton className="h-9" />
      </div>
    );
  } else if (rows.length === 0) {
    sourceList = (
      <div className="rounded border border-dashed bg-muted/40 px-3 py-4 text-xs text-muted-foreground">
        {i18nT(target.emptyMessage)}
      </div>
    );
  } else {
    sourceList = (
      <div className="flex max-h-72 flex-col gap-1 overflow-y-auto rounded border bg-card p-1">
        {rows.map((row) => {
          const selected = row.id === pickedId;
          const detail =
            typeof row.detail === "string"
              ? row.detail
              : row.detail
                ? i18nT(row.detail)
                : "";
          return (
            <button
              key={row.id}
              type="button"
              onClick={() => setPickedId(row.id)}
              className={`flex items-center gap-2 rounded border px-2 py-1.5 text-left text-sm transition-colors ${
                selected
                  ? "selection-glass text-foreground"
                  : "border-transparent hover:bg-surface-hover"
              }`}
            >
              <SourceIcon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
              <span className="flex-1 truncate">{row.label}</span>
              {detail && (
                <span className="text-xs tabular-nums text-muted-foreground">
                  {detail}
                </span>
              )}
            </button>
          );
        })}
      </div>
    );
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{i18nT(target.title)}</DialogTitle>
          <DialogDescription>{i18nT(target.description)}</DialogDescription>
        </DialogHeader>
        <div className="mt-4 flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-foreground">
              {i18nT(target.sourceLabel)}
            </label>
            {sourceList}
            {error && <p className="text-xs text-destructive">{error}</p>}
          </div>
          {target.nameField && (
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="workspace-name"
                className="text-xs font-medium text-foreground"
              >
                {i18nT(target.nameField.label)}
              </label>
              <Input
                id="workspace-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={i18nT(target.nameField.placeholder)}
              />
            </div>
          )}
          <CreateDestinationField
            projectId={projectId}
            destination={destination}
            label={
              target.nameField
                ? undefined
                : i18nT("Location for a new workspace")
            }
          />
        </div>
        <DialogFooter className="mt-6">
          <Button
            type="button"
            variant="outline"
            onClick={() => onOpenChange(false)}
          >
            {i18nT("Cancel")}
          </Button>
          <Button
            type="button"
            onClick={submit}
            disabled={!pickedId || !destination.folder}
          >
            {i18nT(target.submitLabel)}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
