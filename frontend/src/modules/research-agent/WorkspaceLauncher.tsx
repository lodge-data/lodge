import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getWorkspaceOpenPath } from "@/hooks/workspaceRegistry";
import { IconArrowRight } from "@tabler/icons-react";
import { EmptyState } from "@/components/ui/empty-state";
import { SearchField } from "@/components/ui/search-field";
import { ErrorNote } from "@/components/ui/section";
import { Skeleton } from "@/components/ui/skeleton";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";
import {
  getPickerSpecs,
  type CreateKindSpec,
  type CreateRowSummary,
} from "@/modules/workspace/createKindRegistry";
import {
  createNamedItem,
  namingFor,
  type NamedCreateAction,
} from "@/modules/workspace/namedCreate";
import { NameNewItemDialog } from "@/modules/workspace/NameNewItemDialog";
import type { SourceBoundWorkspaceKind } from "@/modules/workspace/projectWorkspaceCreateActions";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { useLibraryCreateActivity } from "@/modules/library/createActivity";

const LazyPickSourceForWorkspaceDialog = lazy(() =>
  import("@/modules/workspace/PickSourceForWorkspaceDialog").then(
    ({ PickSourceForWorkspaceDialog }) => ({
      default: PickSourceForWorkspaceDialog,
    }),
  ),
);
interface WorkspaceLauncherProps {
  projectId: string | null;
  onOpenLibrary?: () => void;
  onOpen: (type: WorkspaceType, data: Record<string, unknown>) => void;
}

type Rows = CreateRowSummary[];
/** `undefined` while a kind is still loading. */
type KindState = { rows: Rows; error: string | null } | undefined;

/**
 * One request per project and kind, shared by every launcher mount (the
 * empty pane and the picker overlay mount it separately, and StrictMode
 * mounts twice). Settled rows are kept so reopening shows them at once;
 * a failed request is dropped so Try again re-lists.
 */
const rowRequests = new Map<string, { promise: Promise<Rows>; rows?: Rows }>();

function requestKey(projectId: string, spec: CreateKindSpec): string {
  return `${projectId}:${spec.id}`;
}

function requestRows(projectId: string, spec: CreateKindSpec): Promise<Rows> {
  const key = requestKey(projectId, spec);
  const existing = rowRequests.get(key);
  if (existing) return existing.promise;
  const entry: { promise: Promise<Rows>; rows?: Rows } = {
    promise: spec.picker!.list(projectId, new AbortController().signal),
  };
  entry.promise.then(
    (rows) => {
      entry.rows = rows;
    },
    () => rowRequests.delete(key),
  );
  rowRequests.set(key, entry);
  return entry.promise;
}

function cachedStates(projectId: string | null): Record<string, KindState> {
  if (!projectId) return {};
  return Object.fromEntries(
    getPickerSpecs().map((spec) => {
      const rows = rowRequests.get(requestKey(projectId, spec))?.rows;
      return [spec.id, rows ? { rows, error: null } : undefined];
    }),
  );
}

export function WorkspaceLauncher({
  projectId,
  onOpen,
  onOpenLibrary,
}: WorkspaceLauncherProps) {
  const { t: i18nT } = useI18n();
  const createActivity = useLibraryCreateActivity();
  const navigate = useNavigate();
  const [states, setStates] = useState(() => cachedStates(projectId));
  const [query, setQuery] = useState("");
  const [nameTarget, setNameTarget] = useState<{
    spec: CreateKindSpec;
    action: NamedCreateAction;
  } | null>(null);
  const [pickTarget, setPickTarget] = useState<{
    spec: CreateKindSpec;
    kind: SourceBoundWorkspaceKind;
  } | null>(null);

  const load = useCallback(
    (spec: CreateKindSpec, isCurrent: () => boolean = () => true) => {
      if (!projectId) return;
      requestRows(projectId, spec).then(
        (rows) => {
          if (isCurrent()) {
            setStates((prev) => ({
              ...prev,
              [spec.id]: { rows, error: null },
            }));
          }
        },
        (err: unknown) => {
          if (!isCurrent()) return;
          const error =
            err instanceof Error
              ? err.message
              : defineSourceText("Failed to load");
          setStates((prev) => ({ ...prev, [spec.id]: { rows: [], error } }));
        },
      );
    },
    [projectId],
  );

  // Everything loads up front so the launcher opens on real content; each
  // kind fills in on its own.
  useEffect(() => {
    let current = true;
    setStates(cachedStates(projectId));
    for (const spec of getPickerSpecs()) load(spec, () => current);
    return () => {
      current = false;
    };
  }, [projectId, load]);

  const retry = (spec: CreateKindSpec) => {
    setStates((prev) => ({ ...prev, [spec.id]: undefined }));
    load(spec);
  };

  // Same dispatch as the Library's create menu: kinds created from a name
  // open the shared name prompt first, source-bound kinds open the source
  // picker, and a model opens the model studio's own walkthrough.
  const handleCreate = useCallback(
    (spec: CreateKindSpec) => {
      if (!projectId) return;
      switch (spec.action.mode) {
        case "blank-form":
        case "create-and-navigate":
          setNameTarget({ spec, action: spec.action });
          break;
        case "pick-source":
          setPickTarget({ spec, kind: spec.action.targetKind });
          break;
        case "upload-files":
        case "install-app-template":
          // Gallery actions without a chat-pane picker.
          break;
        case "open-model-studio":
          onOpen("model_studio", {
            workspace_id: projectId,
            selected_model_id: null,
            creating: true,
          });
          break;
      }
    },
    [projectId, onOpen],
  );

  if (!projectId) {
    return (
      <div className="flex h-full items-center justify-center px-6 text-sm text-muted-foreground">
        {i18nT("Select a project first.")}
      </div>
    );
  }

  const pickerSpecs = getPickerSpecs();
  const needle = query.trim().toLocaleLowerCase();
  const groups = pickerSpecs.map((spec) => {
    const state = states[spec.id];
    const rows = (state?.rows ?? []).map((row) => ({
      id: row.id,
      label: i18nT(row.label),
    }));
    return {
      spec,
      state,
      total: rows.length,
      matches: needle
        ? rows.filter((row) => row.label.toLocaleLowerCase().includes(needle))
        : rows,
    };
  });
  const anyLoading = groups.some((group) => group.state === undefined);
  const emptyMessage = anyLoading
    ? null
    : groups.every((group) => group.total === 0)
      ? i18nT("Nothing here yet. Create something above to get started.")
      : groups.every((group) => group.matches.length === 0)
        ? i18nT("Nothing matches “{query}”.", { query: query.trim() })
        : null;

  return (
    <div className="scrollbar-none flex h-full flex-col gap-5 overflow-y-auto px-4 py-4">
      <div className="flex items-center gap-3">
        <SearchField
          label={i18nT("Search workspaces")}
          placeholder={i18nT("Search workspaces")}
          value={query}
          onValueChange={setQuery}
          density="compact"
          className="min-w-0 flex-1"
        />
        <button
          type="button"
          onClick={() => onOpen("ontology", { workspace_id: projectId })}
          className="inline-flex shrink-0 items-center gap-1 text-label font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {i18nT("Open the Data Map")}
          <IconArrowRight size={14} aria-hidden />
        </button>
        {onOpenLibrary && (
          <button
            type="button"
            onClick={onOpenLibrary}
            className="inline-flex shrink-0 items-center gap-1 text-label font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {i18nT("Open Library")}
            <IconArrowRight size={14} aria-hidden />
          </button>
        )}
      </div>

      <section aria-labelledby="launcher-create">
        <h2
          id="launcher-create"
          className="mb-2 text-label font-semibold text-foreground"
        >
          {i18nT("Create")}
        </h2>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-1.5">
          {pickerSpecs.map((spec) => {
            const Icon = spec.icon;
            return (
              <button
                key={spec.id}
                type="button"
                onClick={() => handleCreate(spec)}
                data-testid={`launcher-create-${spec.id}`}
                className="flex min-w-0 items-center gap-2 rounded-md border bg-card px-2.5 py-2 text-left text-label transition-colors hover:border-foreground/30 hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Icon className="h-4 w-4 shrink-0" aria-hidden />
                <span className="min-w-0 [overflow-wrap:anywhere]">
                  {i18nT(spec.newButtonLabel)}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      <section aria-labelledby="launcher-open" className="flex flex-col gap-4">
        <h2
          id="launcher-open"
          className="text-label font-semibold text-foreground"
        >
          {i18nT("Open")}
        </h2>
        {groups.map(({ spec, state, matches }) => (
          <KindGroup
            key={spec.id}
            spec={spec}
            state={state}
            matches={matches}
            showAll={Boolean(needle)}
            onOpenRow={(rowId) =>
              spec.picker &&
              onOpen(spec.picker.workspaceType, spec.picker.openData(rowId))
            }
            onRetry={() => retry(spec)}
          />
        ))}
        {emptyMessage ? (
          <EmptyState variant="inline" density="compact" title={emptyMessage} />
        ) : null}
      </section>

      {nameTarget && (
        <NameNewItemDialog
          key={nameTarget.spec.id}
          projectId={projectId}
          naming={namingFor(nameTarget.action)}
          onCancel={() => setNameTarget(null)}
          onCreate={async (name, folderId) => {
            const target = nameTarget;
            setNameTarget(null);
            createActivity(name, async () => {
              const row = await createNamedItem(
                target.action,
                projectId,
                name,
                folderId,
              );
              rowRequests.delete(requestKey(projectId, target.spec));
              return () =>
                navigate(
                  target.action.mode === "create-and-navigate"
                    ? target.action.redirectPath(projectId, row.id)
                    : getWorkspaceOpenPath(
                        target.action.kind,
                        projectId,
                        row.id,
                      ),
                );
            });
          }}
        />
      )}

      {pickTarget && (
        <Suspense fallback={null}>
          <LazyPickSourceForWorkspaceDialog
            open
            onOpenChange={(open) => {
              if (!open) setPickTarget(null);
            }}
            projectId={projectId}
            targetKind={pickTarget.kind}
            onResolved={(_workspaceId, path) => {
              rowRequests.delete(requestKey(projectId, pickTarget.spec));
              navigate(path);
            }}
          />
        </Suspense>
      )}
    </div>
  );
}

const COLLAPSED_ROWS = 5;

function KindGroup({
  spec,
  state,
  matches,
  showAll,
  onOpenRow,
  onRetry,
}: {
  spec: CreateKindSpec;
  state: KindState;
  matches: Array<{ id: string; label: string }>;
  showAll: boolean;
  onOpenRow: (rowId: string) => void;
  onRetry: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [expanded, setExpanded] = useState(false);
  if (state && !state.error && matches.length === 0) return null;
  const Icon = spec.icon;
  const visible =
    showAll || expanded ? matches : matches.slice(0, COLLAPSED_ROWS);
  const hidden = matches.length - visible.length;

  return (
    <div data-testid={`launcher-group-${spec.id}`}>
      <div className="mb-1 flex items-center gap-2 text-label text-muted-foreground">
        <Icon className="h-3.5 w-3.5" aria-hidden />
        <h3 className="font-medium">{i18nT(spec.pluralLabel)}</h3>
        {state ? <span>{matches.length}</span> : null}
      </div>
      {state === undefined ? (
        <div
          role="status"
          aria-label={i18nT("Loading {kind}", {
            kind: i18nT(spec.pluralLabel),
          })}
          className="flex flex-col gap-1"
        >
          <Skeleton className="h-8" />
          <Skeleton className="h-8" />
        </div>
      ) : state.error ? (
        <div className="flex items-start gap-2">
          <ErrorNote>{state.error}</ErrorNote>
          <button
            type="button"
            onClick={onRetry}
            className="shrink-0 py-2 text-label font-medium underline-offset-2 hover:underline"
          >
            {i18nT("Try again")}
          </button>
        </div>
      ) : (
        <ul className="flex flex-col">
          {visible.map((row) => (
            <li key={row.id}>
              <button
                type="button"
                onClick={() => onOpenRow(row.id)}
                className="group flex h-8 w-full min-w-0 items-center justify-between gap-3 rounded px-2 text-left text-sm hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <span className="truncate" title={row.label}>
                  {row.label}
                </span>
                <IconArrowRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100" />
              </button>
            </li>
          ))}
          {hidden > 0 ? (
            <li>
              <button
                type="button"
                onClick={() => setExpanded(true)}
                className="h-8 rounded px-2 text-label font-medium text-muted-foreground hover:text-foreground"
              >
                {i18nT("+{count} more", { count: hidden })}
              </button>
            </li>
          ) : null}
        </ul>
      )}
    </div>
  );
}
