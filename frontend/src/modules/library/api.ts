import { apiFetch } from "@/api/client";
import { getViewAs } from "@/api/viewAs";
import type { AssetKind } from "@/modules/workspace/api";
import type {
  AppTestVersion,
  FolderOut,
  ChildrenPage,
  ItemList,
  FolderCounts,
  TreeNode,
  ItemRef,
  MovePreview,
  MovePosition,
  MoveResult,
  TrashedItem,
  ItemAccess,
  AccessCheck,
  AccessVocabularyDimension,
  FolderAccessInput,
  FolderAccessPreview,
  ListQuery,
  SearchQuery,
  TransferJob,
} from "./types";
export type * from "./types";

const base = (projectId: string) => `/projects/${projectId}/library`;

export async function resolveLibraryFolder(
  projectId: string,
  folderId: string,
  signal?: AbortSignal,
) {
  return folderId === "root"
    ? (await apiFetch<FolderOut>(`${base(projectId)}/folders/root`, { signal }))
        .id
    : folderId;
}

function query(values: Record<string, unknown>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) {
      for (const entry of value) params.append(key, String(entry));
    } else {
      params.set(key, String(value));
    }
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  body: JSON.stringify(body),
});

export class ConfirmAccessChange extends Error {
  readonly preview: MovePreview | FolderAccessPreview;
  constructor(preview: MovePreview | FolderAccessPreview) {
    super("Confirm the change in who can see these items");
    this.preview = preview;
  }
}

export const libraryApi = {
  transfers: (projectId: string, offset = 0, signal?: AbortSignal) =>
    apiFetch<TransferJob[]>(
      `${base(projectId)}/transfers?offset=${offset}&limit=50`,
      { signal },
    ),
  startTransfer: (
    projectId: string,
    operation: "copy" | "download",
    items: ItemRef[],
    destinationId?: string,
  ) =>
    apiFetch<TransferJob>(
      `${base(projectId)}/transfers`,
      json({
        operation,
        items,
        destination_id: destinationId === "root" ? undefined : destinationId,
      }),
    ),
  transfer: (projectId: string, id: string, signal?: AbortSignal) =>
    apiFetch<TransferJob>(`${base(projectId)}/transfers/${id}`, { signal }),
  cancelTransfer: (projectId: string, id: string) =>
    apiFetch<TransferJob>(`${base(projectId)}/transfers/${id}/cancel`, {
      method: "POST",
    }),
  transferResults: (projectId: string, id: string, offset = 0) =>
    apiFetch<{ items: ItemRef[]; has_more: boolean }>(
      `${base(projectId)}/transfers/${id}/results?offset=${offset}&limit=100`,
    ),
  folder: (projectId: string, folderId: string) =>
    apiFetch<FolderOut>(`${base(projectId)}/folders/${folderId}`),
  children: (
    projectId: string,
    folderId: string,
    q: ListQuery = {},
    signal?: AbortSignal,
  ) =>
    apiFetch<ChildrenPage>(
      `${base(projectId)}/folders/${folderId}/children${query({ ...q })}`,
      { signal },
    ),
  counts: (projectId: string, folderId: string, kind?: AssetKind[]) =>
    apiFetch<FolderCounts>(
      `${base(projectId)}/folders/${folderId}/counts${query({ kind })}`,
    ),
  tree: (projectId: string, parentId?: string) =>
    apiFetch<TreeNode[]>(
      `${base(projectId)}/tree${query({ parent_id: parentId })}`,
    ),
  listTrash: (projectId: string, q: { limit?: number; offset?: number } = {}) =>
    apiFetch<ItemList>(`${base(projectId)}/trash${query({ ...q })}`),
  starred: (projectId: string, q: { limit?: number; offset?: number } = {}) =>
    apiFetch<ItemList>(`${base(projectId)}/starred${query({ ...q })}`),
  recent: (projectId: string, q: { limit?: number; offset?: number } = {}) =>
    apiFetch<ItemList>(`${base(projectId)}/recent${query({ ...q })}`),
  /** The caller's My files folder, created the first time it is asked for.
   *
   * None while viewing as someone: that view is read only and shows no one's
   * personal files. */
  myFiles: (projectId: string): Promise<FolderOut | null> =>
    getViewAs()
      ? Promise.resolve(null)
      : apiFetch<FolderOut>(`${base(projectId)}/my-files`),
  /** The caller's own unmerged test versions of the project's apps. */
  myAppVersions: (projectId: string) =>
    apiFetch<AppTestVersion[]>(`${base(projectId)}/my-app-versions`),
  shared: (projectId: string, q: { limit?: number; offset?: number } = {}) =>
    apiFetch<ItemList>(`${base(projectId)}/shared${query({ ...q })}`),
  search: (projectId: string, q: SearchQuery, signal?: AbortSignal) =>
    apiFetch<ItemList>(`${base(projectId)}/search${query({ ...q })}`, {
      signal,
    }),

  createFolder: (projectId: string, parentId: string | null, name: string) =>
    apiFetch<FolderOut>(
      `${base(projectId)}/folders`,
      json({ parent_id: parentId, name }),
    ),
  createFolderPaths: (
    projectId: string,
    parentId: string | null,
    paths: string[],
    signal?: AbortSignal,
  ) =>
    apiFetch<{ folders: Record<string, string> }>(
      `${base(projectId)}/folders/paths`,
      { ...json({ parent_id: parentId, paths }), signal },
    ),
  renameFolder: (
    projectId: string,
    folderId: string,
    name: string,
    expectedName?: string,
  ) =>
    apiFetch<{ folder: FolderOut; old_name: string }>(
      `${base(projectId)}/folders/${folderId}`,
      {
        method: "PATCH",
        body: JSON.stringify({ name, expected_name: expectedName }),
      },
    ),
  renameAsset: (
    kind: string,
    id: string,
    name: string,
    expectedName?: string,
  ) =>
    apiFetch<{ name: string; old_name: string }>(`/assets/${kind}/${id}/name`, {
      method: "PATCH",
      body: JSON.stringify({ name, expected_name: expectedName }),
    }),
  renameShortcut: (
    projectId: string,
    id: string,
    name: string | null,
    expectedName?: string | null,
  ) =>
    apiFetch<{ id: string; name: string | null; old_name: string | null }>(
      `${base(projectId)}/shortcuts/${id}`,
      {
        method: "PATCH",
        body: JSON.stringify({ name, expected_name: expectedName }),
      },
    ),

  previewMove: (projectId: string, items: ItemRef[], destinationId: string) =>
    apiFetch<MovePreview>(
      `${base(projectId)}/move/preview`,
      json({ items, destination_id: destinationId }),
    ),
  move: async (
    projectId: string,
    items: ItemRef[],
    destinationId: string,
    confirmationToken?: string,
    keepSharing = false,
  ): Promise<MoveResult> => {
    try {
      return await apiFetch<MoveResult>(
        `${base(projectId)}/move`,
        json({
          items,
          destination_id: destinationId,
          confirmation_token: confirmationToken,
          keep_sharing: keepSharing,
        }),
      );
    } catch (error) {
      const detail = (error as { rawDetail?: unknown }).rawDetail as
        { code?: string; preview?: MovePreview } | undefined;
      if (detail?.code === "confirm_access_change" && detail.preview) {
        throw new ConfirmAccessChange(detail.preview);
      }
      throw error;
    }
  },

  undoMove: async (
    projectId: string,
    positions: MovePosition[],
    confirmationToken?: string,
    keepSharing = false,
  ): Promise<void> => {
    try {
      return await apiFetch<void>(
        `${base(projectId)}/move/undo`,
        json({
          positions,
          confirmation_token: confirmationToken,
          keep_sharing: keepSharing,
        }),
      );
    } catch (error) {
      const detail = (
        error as { rawDetail?: { code?: string; preview?: MovePreview } }
      ).rawDetail;
      if (detail?.code === "confirm_access_change" && detail.preview)
        throw new ConfirmAccessChange(detail.preview);
      throw error;
    }
  },

  trash: (projectId: string, items: ItemRef[], emptyFoldersOnly = false) =>
    apiFetch<{ trashed: TrashedItem[] }>(
      `${base(projectId)}/trash`,
      json({ items, empty_folders_only: emptyFoldersOnly }),
    ),
  restore: async (
    projectId: string,
    trashIds: string[],
    destinationId?: string,
    confirmationToken?: string,
    keepSharing = false,
  ) => {
    try {
      return await apiFetch<{ restored: ItemRef[] }>(
        `${base(projectId)}/trash/restore`,
        json({
          trash_ids: trashIds,
          destination_id: destinationId,
          confirmation_token: confirmationToken,
          keep_sharing: keepSharing,
        }),
      );
    } catch (error) {
      const detail = (
        error as { rawDetail?: { code?: string; preview?: MovePreview } }
      ).rawDetail;
      if (detail?.code === "confirm_access_change" && detail.preview)
        throw new ConfirmAccessChange(detail.preview);
      throw error;
    }
  },
  deleteForever: (projectId: string, trashIds: string[]) =>
    apiFetch<{ deleted: number }>(
      `${base(projectId)}/trash/delete`,
      json({ trash_ids: trashIds }),
    ),
  emptyTrash: (projectId: string) =>
    apiFetch<{ deleted: number }>(`${base(projectId)}/trash/empty`, {
      method: "POST",
    }),

  star: (projectId: string, items: ItemRef[], starred: boolean) =>
    apiFetch<{ changed: number }>(
      `${base(projectId)}/stars`,
      json({ items, starred }),
    ),
  /** Nothing while viewing as someone: opening an item there must not add it
   * to anyone's recent items. */
  recordRecent: (projectId: string, item: ItemRef): Promise<void> =>
    getViewAs()
      ? Promise.resolve()
      : apiFetch<void>(`${base(projectId)}/recents`, {
          ...json({ item }),
          preservesReads: true,
        }),
  createShortcut: (
    projectId: string,
    folderId: string,
    target: ItemRef,
    name?: string,
  ) =>
    apiFetch<{ id: string; name: string | null }>(
      `${base(projectId)}/shortcuts`,
      json({ folder_id: folderId, target, name }),
    ),

  itemAccess: (projectId: string, type: string, id: string) =>
    apiFetch<{
      access: ItemAccess;
      can_manage_folder: boolean;
      can_check_access: boolean;
      folder_settings: FolderAccessInput | null;
      can_share: boolean;
      can_share_externally: boolean;
    }>(`${base(projectId)}/items/${type}/${id}/access`),
  checkAccess: (
    projectId: string,
    type: string,
    id: string,
    principalId: string,
    principalKind: "user" | "service_account" | "guest" = "user",
  ) =>
    apiFetch<AccessCheck>(
      `${base(projectId)}/items/${type}/${id}/access/check`,
      json({ principal_kind: principalKind, principal_id: principalId }),
    ),
  principalOptions: (projectId: string) =>
    apiFetch<{
      users: { id: string; name: string }[];
      guests: { id: string; name: string }[];
      service_accounts: { id: string; name: string }[];
    }>(`${base(projectId)}/access/principals`),
  vocabulary: (projectId: string) =>
    apiFetch<{ dimensions: AccessVocabularyDimension[] }>(
      `${base(projectId)}/access/vocabulary`,
    ),
  previewFolderAccess: (
    projectId: string,
    folderId: string,
    input: FolderAccessInput,
  ) =>
    apiFetch<FolderAccessPreview>(
      `${base(projectId)}/folders/${folderId}/access/preview`,
      json(input),
    ),
  setFolderAccess: async (
    projectId: string,
    folderId: string,
    input: FolderAccessInput,
    confirmationToken?: string,
  ): Promise<FolderAccessPreview> => {
    try {
      return await apiFetch<FolderAccessPreview>(
        `${base(projectId)}/folders/${folderId}/access`,
        {
          method: "PUT",
          body: JSON.stringify({
            ...input,
            confirmation_token: confirmationToken,
          }),
        },
      );
    } catch (error) {
      const detail = (error as { rawDetail?: unknown }).rawDetail as
        { code?: string; preview?: FolderAccessPreview } | undefined;
      if (detail?.code === "confirm_access_change" && detail.preview) {
        throw new ConfirmAccessChange(detail.preview);
      }
      throw error;
    }
  },
};
