import type { AssetDescriptor } from "./api";

type AssetAction = (asset: AssetDescriptor) => void | Promise<void>;

interface CapabilityActionArgs {
  canWrite: boolean;
  pin: AssetAction;
  unpin: AssetAction;
  movePin: (
    asset: AssetDescriptor,
    direction: "up" | "down",
  ) => void | Promise<void>;
  rename: (asset: AssetDescriptor) => void;
  remove: (asset: AssetDescriptor) => void;
  addTag: (
    asset: AssetDescriptor,
    label: string,
    color?: string,
  ) => void | Promise<void>;
  removeTag: (asset: AssetDescriptor, label: string) => void | Promise<void>;
  archive: AssetAction;
  restore: AssetAction;
  toggleLive: AssetAction;
  toggleSelect: (asset: AssetDescriptor, shiftKey?: boolean) => void;
  toggleGroupSelect: (assets: AssetDescriptor[]) => void;
}

export function projectWorkspaceCapabilityActions(args: CapabilityActionArgs) {
  if (!args.canWrite) {
    return { mutationActions: {}, inspectorMutationActions: {} };
  }
  return {
    mutationActions: {
      onPin: args.pin,
      onUnpin: args.unpin,
      onMovePin: args.movePin,
      onRename: args.rename,
      onDelete: args.remove,
      onAddTag: args.addTag,
      onRemoveTag: args.removeTag,
      onArchive: args.archive,
      onRestore: args.restore,
      onToggleLive: args.toggleLive,
      onToggleSelect: args.toggleSelect,
      onToggleGroupSelect: args.toggleGroupSelect,
    },
    inspectorMutationActions: {
      onRename: args.rename,
      onDelete: args.remove,
      onArchive: args.archive,
      onRestore: args.restore,
      onPin: args.pin,
      onUnpin: args.unpin,
    },
  };
}
