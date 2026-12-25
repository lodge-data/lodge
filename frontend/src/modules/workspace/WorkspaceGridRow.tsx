import { AssetGridCard } from "./AssetGridCard";
import type { AssetDescriptor } from "./api";
import { selectionKey } from "./format";

export interface WorkspaceGridRowProps {
  assets: AssetDescriptor[];
  columnsPerRow: number;
  firstFlatAssetIndex: number;
  onOpen?: (asset: AssetDescriptor) => void;
  onInspect?: (asset: AssetDescriptor) => void;
  onRename?: (asset: AssetDescriptor) => void;
  onDelete?: (asset: AssetDescriptor) => void;
  onPublish?: (asset: AssetDescriptor) => void;
  onArchive?: (asset: AssetDescriptor) => Promise<void> | void;
  onRestore?: (asset: AssetDescriptor) => Promise<void> | void;
  onToggleLive?: (asset: AssetDescriptor) => Promise<void> | void;
  selection?: Set<string>;
  onToggleSelect?: (asset: AssetDescriptor, shiftKey?: boolean) => void;
  anySelected: boolean;
  focusedIndex?: number | null;
  activeAssetKey?: string | null;
}

export function WorkspaceGridRow({
  assets,
  columnsPerRow,
  firstFlatAssetIndex,
  onOpen,
  onInspect,
  onRename,
  onDelete,
  onPublish,
  onArchive,
  onRestore,
  onToggleLive,
  selection,
  onToggleSelect,
  anySelected,
  focusedIndex,
  activeAssetKey,
}: WorkspaceGridRowProps) {
  return (
    <div
      className="grid gap-3"
      style={{
        gridTemplateColumns: `repeat(${Math.max(columnsPerRow, 1)}, minmax(0, 1fr))`,
      }}
    >
      {assets.map((asset, colIdx) => {
        const flatIdx = firstFlatAssetIndex + colIdx;
        const key = selectionKey(asset);
        return (
          <AssetGridCard
            key={key}
            asset={asset}
            onClick={onInspect ?? onOpen}
            onRename={onRename}
            onDelete={onDelete}
            onPublish={onPublish}
            onArchive={onArchive}
            onRestore={onRestore}
            onToggleLive={onToggleLive}
            selected={selection?.has(key)}
            onToggleSelect={onToggleSelect}
            anySelected={anySelected}
            focused={focusedIndex === flatIdx}
            active={activeAssetKey === key}
          />
        );
      })}
    </div>
  );
}
