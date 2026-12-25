import type { DragEvent, MouseEvent, ReactNode } from "react";

export type FileTreeRowKind = "branch" | "leaf";

export interface FileTreeRow<TData> {
  key: string;
  parentKey: string | null;
  level: number;
  kind: FileTreeRowKind;
  isExpanded: boolean;
  isDraggable: boolean;
  isSelectable: boolean;
  data: TData;
}

export interface FileTreeRowRenderArgs<TData> {
  row: FileTreeRow<TData>;
  isSelected: boolean;
  isFocused: boolean;
  isDropTarget: boolean;
  isMarqueePreview: boolean;
  onToggleExpanded: () => void;
}

export interface FileTreeDragHandlers<TData> {
  onDragStart?: (
    event: DragEvent<HTMLDivElement>,
    row: FileTreeRow<TData>,
  ) => void;
  onDragOver?: (
    event: DragEvent<HTMLDivElement>,
    row: FileTreeRow<TData>,
  ) => void;
  onDragLeave?: (row: FileTreeRow<TData>) => void;
  onDragEnd?: () => void;
  onDrop?: (event: DragEvent<HTMLDivElement>, row: FileTreeRow<TData>) => void;
}

export interface FileTreeContextMenuArgs<TData> {
  triggerRow: FileTreeRow<TData>;
  targetRows: FileTreeRow<TData>[];
}

export interface FileTreeProps<TData> extends FileTreeDragHandlers<TData> {
  rows: FileTreeRow<TData>[];

  selectedKeys: string[];
  focusedKey: string | null;
  anchorKey?: string | null;
  dropTargetKey?: string | null;

  renderRow: (args: FileTreeRowRenderArgs<TData>) => ReactNode;

  inlineEditorAfterKey?: string | null;
  renderInlineEditor?: () => ReactNode;
  inlineEditorLevel?: number;

  renderContextMenu?: (args: FileTreeContextMenuArgs<TData>) => ReactNode;
  renderEmptyContextMenu?: () => ReactNode;

  onSelectionChange: (keys: string[]) => void;
  onFocusChange: (key: string | null) => void;
  onAnchorChange?: (key: string | null) => void;

  onRowClick?: (
    row: FileTreeRow<TData>,
    event: MouseEvent<HTMLDivElement>,
  ) => void;
  onRowDoubleClick?: (row: FileTreeRow<TData>) => void;
  onToggleExpanded?: (row: FileTreeRow<TData>) => void;

  enableMarqueeSelect?: boolean;
  enableIndentGuides?: boolean;
  marqueeFilter?: (row: FileTreeRow<TData>) => boolean;

  emptyState?: ReactNode;
  ariaLabel?: string;
  className?: string;
  rowClassName?: string;
  getRowClassName?: (row: FileTreeRow<TData>) => string | undefined;
  indentPixelsPerLevel?: number;
  maxIndentLevel?: number;
  rowRefs?: React.MutableRefObject<Map<string, HTMLElement>>;
}
