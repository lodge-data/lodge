import {
  Fragment,
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  type DragEvent,
  type MouseEvent,
  type ReactNode,
} from "react";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { cn } from "@/lib/utils";
import { FILE_TREE_ROW_ATTR } from "./constants";
import type { FileTreeProps, FileTreeRow } from "./types";
import { useMarqueeSelection } from "./use-marquee-selection";

const DEFAULT_INDENT_PX_PER_LEVEL = 12;
const DEFAULT_MAX_INDENT_LEVEL = 6;
const INDENT_BASE_PX = 10;

interface FileTreeRowContainerProps<TData> {
  row: FileTreeRow<TData>;
  isSelected: boolean;
  isFocused: boolean;
  isDropTarget: boolean;
  isMarqueePreview: boolean;
  paddingLeft: number;
  rowClassName?: string;
  extraRowClassName?: string;
  rowRefs: React.MutableRefObject<Map<string, HTMLElement>>;
  renderRow: FileTreeProps<TData>["renderRow"];
  onRowClick?: (
    row: FileTreeRow<TData>,
    event: MouseEvent<HTMLDivElement>,
  ) => void;
  onRowDoubleClick?: (row: FileTreeRow<TData>) => void;
  onContextMenuCapture: (row: FileTreeRow<TData>) => void;
  onToggleExpanded?: (row: FileTreeRow<TData>) => void;
  onDragStart?: FileTreeProps<TData>["onDragStart"];
  onDragOver?: FileTreeProps<TData>["onDragOver"];
  onDragLeave?: FileTreeProps<TData>["onDragLeave"];
  onDragEnd?: FileTreeProps<TData>["onDragEnd"];
  onDrop?: FileTreeProps<TData>["onDrop"];
}

function FileTreeRowContainerImpl<TData>({
  row,
  isSelected,
  isFocused,
  isDropTarget,
  isMarqueePreview,
  paddingLeft,
  rowClassName,
  extraRowClassName,
  rowRefs,
  renderRow,
  onRowClick,
  onRowDoubleClick,
  onContextMenuCapture,
  onToggleExpanded,
  onDragStart,
  onDragOver,
  onDragLeave,
  onDragEnd,
  onDrop,
}: FileTreeRowContainerProps<TData>) {
  const handleToggleExpanded = () => onToggleExpanded?.(row);

  return (
    <div
      ref={(element) => {
        if (element) rowRefs.current.set(row.key, element);
        else rowRefs.current.delete(row.key);
      }}
      {...{ [FILE_TREE_ROW_ATTR]: "" }}
      data-row-key={row.key}
      draggable={row.isDraggable}
      role="treeitem"
      aria-expanded={row.kind === "leaf" ? undefined : row.isExpanded}
      aria-selected={isSelected}
      tabIndex={isFocused ? 0 : -1}
      onClick={(event) => onRowClick?.(row, event)}
      onDoubleClick={() => onRowDoubleClick?.(row)}
      onContextMenuCapture={() => onContextMenuCapture(row)}
      onDragStart={(event: DragEvent<HTMLDivElement>) =>
        onDragStart?.(event, row)
      }
      onDragEnd={onDragEnd}
      onDragLeave={() => onDragLeave?.(row)}
      onDragOver={(event: DragEvent<HTMLDivElement>) =>
        onDragOver?.(event, row)
      }
      onDrop={(event: DragEvent<HTMLDivElement>) => onDrop?.(event, row)}
      style={{ paddingLeft }}
      className={cn(
        "relative w-full min-w-0 rounded-sm px-1.5 py-0.5 text-left text-[12px] hover:bg-accent/60",
        isSelected && "bg-accent/70",
        isFocused && "ring-1 ring-border",
        isDropTarget && "bg-accent",
        isMarqueePreview && "bg-selection-fill ring-1 ring-inset ring-selection-border",
        rowClassName,
        extraRowClassName,
      )}
    >
      {renderRow({
        row,
        isSelected,
        isFocused,
        isDropTarget,
        isMarqueePreview,
        onToggleExpanded: handleToggleExpanded,
      })}
    </div>
  );
}

const FileTreeRowContainer = memo(
  FileTreeRowContainerImpl,
) as typeof FileTreeRowContainerImpl;

export function FileTree<TData>({
  rows,
  selectedKeys,
  focusedKey,
  dropTargetKey,
  renderRow,
  inlineEditorAfterKey,
  renderInlineEditor,
  inlineEditorLevel,
  renderContextMenu,
  renderEmptyContextMenu,
  onSelectionChange,
  onFocusChange,
  onAnchorChange,
  onRowClick,
  onRowDoubleClick,
  onToggleExpanded,
  onDragStart,
  onDragOver,
  onDragLeave,
  onDragEnd,
  onDrop,
  enableMarqueeSelect = true,
  enableIndentGuides = true,
  marqueeFilter,
  emptyState,
  ariaLabel,
  className,
  rowClassName,
  getRowClassName,
  indentPixelsPerLevel = DEFAULT_INDENT_PX_PER_LEVEL,
  maxIndentLevel = DEFAULT_MAX_INDENT_LEVEL,
  rowRefs: externalRowRefs,
}: FileTreeProps<TData>) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const internalRowRefs = useRef(new Map<string, HTMLElement>());
  const rowRefs = externalRowRefs ?? internalRowRefs;

  const selectedSet = useMemo(() => new Set(selectedKeys), [selectedKeys]);
  const rowsByKey = useMemo(() => {
    const map = new Map<string, FileTreeRow<TData>>();
    for (const row of rows) map.set(row.key, row);
    return map;
  }, [rows]);

  const latestRef = useRef({
    onRowClick,
    onRowDoubleClick,
    onToggleExpanded,
    onDragStart,
    onDragOver,
    onDragLeave,
    onDragEnd,
    onDrop,
    onSelectionChange,
    onFocusChange,
    onAnchorChange,
    selectedKeys,
    selectedSet,
    rowsByKey,
  });
  useEffect(() => {
    latestRef.current = {
      onRowClick,
      onRowDoubleClick,
      onToggleExpanded,
      onDragStart,
      onDragOver,
      onDragLeave,
      onDragEnd,
      onDrop,
      onSelectionChange,
      onFocusChange,
      onAnchorChange,
      selectedKeys,
      selectedSet,
      rowsByKey,
    };
  });

  const stableOnRowClick = useCallback(
    (row: FileTreeRow<TData>, event: MouseEvent<HTMLDivElement>) => {
      latestRef.current.onRowClick?.(row, event);
    },
    [],
  );
  const stableOnRowDoubleClick = useCallback((row: FileTreeRow<TData>) => {
    latestRef.current.onRowDoubleClick?.(row);
  }, []);
  const stableOnToggleExpanded = useCallback((row: FileTreeRow<TData>) => {
    latestRef.current.onToggleExpanded?.(row);
  }, []);
  const stableOnDragStart = useCallback(
    (event: DragEvent<HTMLDivElement>, row: FileTreeRow<TData>) => {
      latestRef.current.onDragStart?.(event, row);
    },
    [],
  );
  const stableOnDragOver = useCallback(
    (event: DragEvent<HTMLDivElement>, row: FileTreeRow<TData>) => {
      latestRef.current.onDragOver?.(event, row);
    },
    [],
  );
  const stableOnDragLeave = useCallback((row: FileTreeRow<TData>) => {
    latestRef.current.onDragLeave?.(row);
  }, []);
  const stableOnDragEnd = useCallback(() => {
    latestRef.current.onDragEnd?.();
  }, []);
  const stableOnDrop = useCallback(
    (event: DragEvent<HTMLDivElement>, row: FileTreeRow<TData>) => {
      latestRef.current.onDrop?.(event, row);
    },
    [],
  );
  const stableContextMenuCapture = useCallback((row: FileTreeRow<TData>) => {
    if (!row.isSelectable) return;
    if (latestRef.current.selectedSet.has(row.key)) return;
    latestRef.current.onSelectionChange([row.key]);
    latestRef.current.onFocusChange(row.key);
    latestRef.current.onAnchorChange?.(row.key);
  }, []);

  const rowEligibility = useCallback(
    (key: string) => {
      const row = rowsByKey.get(key);
      if (!row) return false;
      if (!row.isSelectable) return false;
      return marqueeFilter ? marqueeFilter(row) : true;
    },
    [marqueeFilter, rowsByKey],
  );

  const handleMarqueeCommit = useCallback(
    ({ hitKeys, additive }: { hitKeys: string[]; additive: boolean }) => {
      const {
        selectedKeys: latestSelected,
        onSelectionChange: latestOnSelectionChange,
        onFocusChange: latestOnFocus,
        onAnchorChange: latestOnAnchor,
      } = latestRef.current;
      if (additive) {
        const merged = new Set(latestSelected);
        for (const key of hitKeys) merged.add(key);
        latestOnSelectionChange(Array.from(merged));
      } else {
        latestOnSelectionChange(hitKeys);
      }
      if (hitKeys.length) {
        const lastKey = hitKeys[hitKeys.length - 1];
        latestOnFocus(lastKey);
        latestOnAnchor?.(lastKey);
      } else if (!additive) {
        latestOnFocus(null);
        latestOnAnchor?.(null);
      }
    },
    [],
  );

  const marquee = useMarqueeSelection({
    enabled: enableMarqueeSelect,
    containerRef,
    rowRefs,
    rowEligibility,
    onCommit: handleMarqueeCommit,
  });

  const marqueePreviewSet = useMemo(() => {
    if (!marquee) return null;
    return new Set(marquee.hitKeys);
  }, [marquee]);

  const handleEmptyAreaMouseDown = useCallback(
    (event: MouseEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      const target = event.target as HTMLElement;
      if (target.closest(`[${FILE_TREE_ROW_ATTR}]`)) return;
      if (event.shiftKey || event.metaKey || event.ctrlKey) return;
      const { selectedKeys: latestSelected, onSelectionChange: latestOnSel } =
        latestRef.current;
      if (latestSelected.length) latestOnSel([]);
    },
    [],
  );

  const indentGuideStyles = useMemo(() => {
    const guides: Array<{ level: number; left: number }> = [];
    if (!enableIndentGuides) return guides;
    for (let level = 1; level <= maxIndentLevel; level += 1) {
      guides.push({
        level,
        left: INDENT_BASE_PX + (level - 1) * indentPixelsPerLevel + 8,
      });
    }
    return guides;
  }, [enableIndentGuides, indentPixelsPerLevel, maxIndentLevel]);

  return (
    <div
      ref={containerRef}
      role="tree"
      aria-label={ariaLabel}
      onMouseDownCapture={handleEmptyAreaMouseDown}
      className={cn(
        "relative min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-1 py-1",
        className,
      )}
    >
      {enableIndentGuides && (
        <div aria-hidden className="pointer-events-none absolute inset-0 z-0">
          {indentGuideStyles.map((guide) => (
            <span
              key={guide.level}
              className="absolute top-0 bottom-0 w-px bg-border/40"
              style={{ left: guide.left }}
            />
          ))}
        </div>
      )}

      <div className="relative z-10">
        {rows.map((row) => {
          const isSelected = selectedSet.has(row.key);
          const isFocused = focusedKey === row.key;
          const isDropTarget = dropTargetKey === row.key;
          const isMarqueePreview = marqueePreviewSet
            ? marqueePreviewSet.has(row.key)
            : false;
          const paddingLeft =
            INDENT_BASE_PX +
            Math.min(row.level, maxIndentLevel) * indentPixelsPerLevel;

          const contextMenuContent = renderContextMenu
            ? renderContextMenu({
                triggerRow: row,
                targetRows:
                  selectedSet.has(row.key) && selectedKeys.length > 1
                    ? selectedKeys
                        .map((key) => rowsByKey.get(key))
                        .filter(
                          (value): value is FileTreeRow<TData> => value != null,
                        )
                    : [row],
              })
            : null;

          const containerNode = (
            <FileTreeRowContainer<TData>
              row={row}
              isSelected={isSelected}
              isFocused={isFocused}
              isDropTarget={isDropTarget}
              isMarqueePreview={isMarqueePreview}
              paddingLeft={paddingLeft}
              rowClassName={rowClassName}
              extraRowClassName={getRowClassName?.(row)}
              rowRefs={rowRefs}
              renderRow={renderRow}
              onRowClick={stableOnRowClick}
              onRowDoubleClick={stableOnRowDoubleClick}
              onContextMenuCapture={stableContextMenuCapture}
              onToggleExpanded={stableOnToggleExpanded}
              onDragStart={stableOnDragStart}
              onDragOver={stableOnDragOver}
              onDragLeave={stableOnDragLeave}
              onDragEnd={stableOnDragEnd}
              onDrop={stableOnDrop}
            />
          );

          const inlineEditor =
            inlineEditorAfterKey === row.key && renderInlineEditor ? (
              <div
                className="flex items-center gap-2 px-2 py-1"
                style={{
                  paddingLeft:
                    INDENT_BASE_PX +
                    Math.min(inlineEditorLevel ?? row.level, maxIndentLevel) *
                      indentPixelsPerLevel,
                }}
              >
                {renderInlineEditor()}
              </div>
            ) : null;

          const rowBody: ReactNode = contextMenuContent ? (
            <ContextMenu>
              <ContextMenuTrigger asChild>
                <div>{containerNode}</div>
              </ContextMenuTrigger>
              <ContextMenuContent className="w-44">
                {contextMenuContent}
              </ContextMenuContent>
            </ContextMenu>
          ) : (
            containerNode
          );

          return (
            <Fragment key={row.key}>
              {rowBody}
              {inlineEditor}
            </Fragment>
          );
        })}

        {rows.length === 0 && emptyState}
      </div>

      {marquee && (
        <div
          aria-hidden
          className="pointer-events-none fixed z-50 selection-marquee"
          style={{
            left: marquee.rect.left,
            top: marquee.rect.top,
            width: marquee.rect.width,
            height: marquee.rect.height,
          }}
        />
      )}

      {renderEmptyContextMenu && rows.length === 0 && (
        <EmptyAreaContextMenu render={renderEmptyContextMenu} />
      )}
    </div>
  );
}

function EmptyAreaContextMenu({ render }: { render: () => ReactNode }) {
  return (
    <ContextMenu>
      <ContextMenuTrigger asChild>
        <div className="absolute inset-0" />
      </ContextMenuTrigger>
      <ContextMenuContent className="w-44">{render()}</ContextMenuContent>
    </ContextMenu>
  );
}
