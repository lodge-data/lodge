import {
  readEditorBridgeService,
  readSpreadsheetEditorVisible,
  spreadsheetPresenceActivityFromEditorState,
} from "./spreadsheetUniverFacades";
import type { SpreadsheetPresenceActivity } from "./presenceOverlay";

export interface UniverMountEditorBridgeParams {
  facade: unknown;
  editorBridgeServiceToken: unknown;
  publishLocalEditingActivity: (
    activity: SpreadsheetPresenceActivity | null,
  ) => void;
}

export interface UniverMountEditorBridge {
  publishEditorBridgeActivity: () => void;
  editorStateSubscription: { unsubscribe?: () => void } | undefined;
  editorVisibleSubscription: { unsubscribe?: () => void } | undefined;
}

/**
 * Groups the editor-bridge activity closures the Univer mount effect
 * wires up once the workbook facade is available. Extracted verbatim
 * from the mount effect.
 */
export function createUniverMountEditorBridge(
  params: UniverMountEditorBridgeParams,
): UniverMountEditorBridge {
  const { facade, editorBridgeServiceToken, publishLocalEditingActivity } =
    params;

  const editorBridge = readEditorBridgeService(facade, editorBridgeServiceToken);

  const publishEditorBridgeActivity = () => {
    const visible = readSpreadsheetEditorVisible(editorBridge);
    if (!visible) {
      publishLocalEditingActivity(null);
      return;
    }
    const activity =
      spreadsheetPresenceActivityFromEditorState(
        editorBridge?.getEditCellState?.(),
      ) ??
      spreadsheetPresenceActivityFromEditorState(
        editorBridge?.getEditLocation?.(),
      );
    if (activity) publishLocalEditingActivity(activity);
  };

  const editorStateSubscription = editorBridge?.currentEditCellState$?.subscribe?.(
    () => publishEditorBridgeActivity(),
  );
  const editorVisibleSubscription = editorBridge?.visible$?.subscribe?.(() =>
    publishEditorBridgeActivity(),
  );

  return {
    publishEditorBridgeActivity,
    editorStateSubscription,
    editorVisibleSubscription,
  };
}
