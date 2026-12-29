import type { AssetDescriptor, AssetKind } from "@/modules/workspace/api";

/** Folder-browser types and requests. Mirrors backend/modules/library/schemas.py. */

export type LibrarySortKey = "name" | "modified" | "created" | "size" | "kind";
export type LibrarySortDirection = "asc" | "desc";
export type LibraryItemType = "folder" | "shortcut" | "asset";

export interface PathSegment {
  id: string;
  name: string;
  kind: FolderKind;
}

export interface FolderPath {
  segments: PathSegment[];
  /** A higher ancestor exists that the caller cannot see. */
  truncated: boolean;
}

export interface ShortcutTarget {
  type: string;
  id: string;
  name: string;
  folder_id: string | null;
}

export interface LibraryItem {
  item_type: LibraryItemType;
  /** "folder", "shortcut", or the asset kind. */
  type: string;
  id: string;
  name: string;
  created_at: string;
  modified_at: string;
  starred: boolean;
  restricted: boolean;
  folder_id: string | null;
  path: FolderPath | null;
  asset: AssetDescriptor | null;
  shortcut: ShortcutTarget | null;
  folder_kind?: FolderKind | null;
  has_subfolders: boolean | null;
  trashed_at: string | null;
  trash_id: string | null;
  days_remaining: number | null;
  /** Complete transfers the server supports for this item's type. */
  transfers: LibraryTransfer[];
  /** Shared with me: when it was shared and whose My files it came from. */
  shared_at?: string | null;
  owner_id?: string | null;
  owner_name?: string | null;
  /** The asset's full note; its tags ride on ``asset.tags``. */
  note?: string | null;
}

export type LibraryTransfer = "copy" | "download";

export type FolderKind =
  "folder" | "personal" | "former_members" | "former_member";

export interface FolderOut {
  id: string;
  name: string;
  parent_id: string | null;
  is_root: boolean;
  restricted: boolean;
  path: FolderPath;
  starred: boolean;
  kind: FolderKind;
  /** The caller's My files, or a folder inside it. */
  in_my_files: boolean;
}

/** An app as it stands on one of the caller's own open branches. */
export interface AppTestVersion {
  app_id: string;
  name: string;
  branch_id: string;
  branch_name: string;
  updated_at: string;
}

export interface ChildrenPage {
  folder: FolderOut;
  items: LibraryItem[];
  offset: number;
  limit: number;
  has_more: boolean;
}

export interface ItemList {
  folder?: FolderOut | null;
  items: LibraryItem[];
  offset: number;
  limit: number;
  has_more: boolean;
}

export interface FolderCounts {
  folders: number;
  items: number;
}

export interface TreeNode {
  id: string;
  name: string;
  parent_id: string | null;
  has_children: boolean;
  restricted: boolean;
  kind: FolderKind;
}

export interface ItemRef {
  type: string;
  id: string;
}

export interface MovePreview {
  confirmation_token: string;
  item_count: number;
  access_changed_count: number;
  message: string | null;
  /** Items leaving the caller's My files: they open to the destination. */
  leaving_my_files_count: number;
  /** Items entering the caller's My files: they become private. */
  entering_my_files_count: number;
  destination_name: string | null;
}

export interface MovePosition {
  type: string;
  id: string;
  expected_folder_id: string;
  restore_folder_id: string;
}

export interface MovedItem {
  type: string;
  id: string;
  from_folder_id: string;
}

export interface MoveResult {
  moved: MovedItem[];
  preview: MovePreview;
}

export interface TrashedItem {
  type: string;
  id: string;
  trash_id: string;
}

export interface NamedKey {
  id: string;
  name: string;
}

export interface ScopeClause {
  dimension_id: string;
  dimension_name: string;
  keys: NamedKey[];
}

export interface AccessSource {
  kind: string;
  label: string;
  folder_id: string | null;
  source_id: string | null;
  scopes: ScopeClause[];
  markings: NamedKey[];
}

export interface ItemAccess {
  open: boolean;
  scopes: ScopeClause[];
  markings: NamedKey[];
  sources: AccessSource[];
}

export interface AccessCheck {
  allowed: boolean;
  missing_scopes: ScopeClause[];
  missing_markings: NamedKey[];
}

export interface AccessVocabularyKey {
  id: string;
  value: string;
  name: string;
}

export interface AccessVocabularyDimension {
  id: string;
  kind: "scope" | "marking";
  key: string;
  name: string;
  keys: AccessVocabularyKey[];
}

export interface FolderAccessInput {
  scopes: { dimension_id: string; key_ids: string[] }[];
  markings: string[];
}

export interface FolderAccessPreview {
  confirmation_token: string;
  changed_count: number;
  messages: string[];
}

export interface ListQuery {
  sort?: LibrarySortKey;
  direction?: LibrarySortDirection;
  limit?: number;
  offset?: number;
  kind?: AssetKind[];
}

export interface SearchQuery {
  q: string;
  sort?: LibrarySortKey;
  direction?: LibrarySortDirection;
  folder_id?: string;
  kind?: AssetKind[];
  owner_id?: string;
  modified_after?: string;
  modified_before?: string;
  limit?: number;
  offset?: number;
}

export interface TransferJob {
  id: string;
  operation: "copy" | "download";
  state: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  completed: number;
  total: number;
  current_label: string | null;
  message: string | null;
  error: string | null;
  cancel_requested: boolean;
  results_count: number;
  downloadable: boolean;
  created_at: string;
}
