import type { MutableRefObject } from "react";
import type * as Y from "yjs";
import { defineSourceText } from "@/lib/i18n";
import { normalizeSpreadsheetWorkbookBounds } from "./workbookSizing";
import { workbookStateFromYDoc } from "./yjsWorkbook";
import type {
  UniverMountFacade,
  UniverMountWorkbookFacade,
} from "./univerMount-types";
import { loadUniverLocale } from "./univerLocale";
import { onUniverRendered } from "./univerRenderReady";

export interface UniverMountBootstrapParams {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  workspaceId: string;
  realtimeDocument: Y.Doc;
  readOnly: boolean;
  locale: string;
  seedRef: MutableRefObject<Record<string, unknown>>;
  isCancelled: () => boolean;
  setBootError: (error: string | null) => void;
  setBooting: (booting: boolean) => void;
}

export interface UniverMountBootstrapResult {
  univerDispose: () => void;
  whenRendered: (ready: () => void) => () => void;
  facade: UniverMountFacade;
  workbook: UniverMountWorkbookFacade;
  selectionsServiceToken: unknown;
  editorBridgeServiceToken: unknown;
}

/**
 * Dynamic-imports the Univer preset bundle, creates the Univer
 * instance + facade against ``containerRef``, and materializes the
 * workbook from the realtime seed. Returns ``null`` when the mount
 * was cancelled mid-boot or the workbook failed to materialize (both
 * already reported via ``setBootError``/``setBooting`` as needed).
 * Extracted verbatim from the mount effect's bootstrap block.
 */
export async function bootstrapUniverMountWorkbook(
  params: UniverMountBootstrapParams,
): Promise<UniverMountBootstrapResult | null> {
  const {
    containerRef,
    workspaceId,
    realtimeDocument,
    readOnly,
    locale,
    seedRef,
    isCancelled,
    setBootError,
    setBooting,
  } = params;

  const [
    { createUniver, defaultTheme, mergeLocales, LifecycleStages },
    presetMod,
    localeBundle,
    ,
    sheetsMod,
    sheetsUiMod,
  ] = await Promise.all([
    import("./univerFactory"),
    import("@univerjs/preset-sheets-core"),
    loadUniverLocale(locale),
    import("@univerjs/preset-sheets-core/lib/index.css"),
    import("@univerjs/sheets"),
    import("@univerjs/sheets-ui"),
  ]);
  if (isCancelled() || !containerRef.current) return null;
  const built = createUniver({
    locale: localeBundle.code as never,
    locales: {
      [localeBundle.code]: mergeLocales(localeBundle.messages as never),
    },
    theme: defaultTheme,
    presets: [
      presetMod.UniverSheetsCorePreset({
        container: containerRef.current,
        header: readOnly ? false : undefined,
        toolbar: readOnly ? false : undefined,
        formulaBar: readOnly ? false : undefined,
        footer: readOnly ? false : undefined,
        contextMenu: readOnly ? false : undefined,
        disableAutoFocus: readOnly ? true : undefined,
        // A reader without edit rights cannot act on "Number stored as text".
        sheets: readOnly ? { disableForceStringAlert: true } : undefined,
      }),
    ],
  });
  if (isCancelled()) {
    built.univer.dispose();
    return null;
  }
  const facade = built.univerAPI as unknown as UniverMountFacade;
  // Univer expects an ``id`` on the workbook; pass through if
  // present, otherwise stamp the workspace id so the facade
  // can route subsequent commands.
  const realtimeSeed = workbookStateFromYDoc(realtimeDocument, seedRef.current);
  const seed = normalizeSpreadsheetWorkbookBounds(
    {
      ...realtimeSeed,
      id: workspaceId,
    },
    workspaceId,
  );
  const workbook: UniverMountWorkbookFacade | null = facade.createWorkbook(
    seed as never,
  );
  if (!workbook) {
    setBootError(defineSourceText("Failed to materialize workbook in Univer"));
    setBooting(false);
    return null;
  }

  return {
    univerDispose: () => built.univer.dispose(),
    whenRendered: (ready) =>
      onUniverRendered(built.univerAPI, LifecycleStages.Rendered, ready),
    facade,
    workbook,
    selectionsServiceToken: sheetsMod.SheetsSelectionsService,
    editorBridgeServiceToken: sheetsUiMod.IEditorBridgeService,
  };
}
