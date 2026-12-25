import { IconEdit, IconExternalLink, IconLoader2 } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { ActionTooltipGroup } from "./AssetInfoActionTooltips";
import { AssetRenameButton } from "@/modules/asset-info/AssetRenameButton";
import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";
import { AssetShareButton } from "@/modules/members/AssetShareButton";
import { ASSET_KIND_LOGOS } from "@/modules/workspace/runtimeLogos";
import { useI18n } from "@/lib/i18n";

interface DocumentInfoActionsProps {
  projectId: string | undefined;
  assetId: string | undefined;
  currentName: string;
  originalUrl: string | null;
  hasOriginalBlob: boolean;
  isSpreadsheetSource: boolean;
  openingEditor: boolean;
  openingWorkbook: boolean;
  onOpenEditor: () => void;
  onOpenWorkbook: () => void;
  onRenamed: () => void;
}

export function DocumentInfoActions({
  projectId,
  assetId,
  currentName,
  originalUrl,
  hasOriginalBlob,
  isSpreadsheetSource,
  openingEditor,
  openingWorkbook,
  onOpenEditor,
  onOpenWorkbook,
  onRenamed,
}: DocumentInfoActionsProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const SpreadsheetLogo = ASSET_KIND_LOGOS.spreadsheet_workspace;
  return (
    <ActionTooltipGroup>
      <AssetRenameButton
        kind="document"
        assetId={assetId}
        currentName={currentName}
        onRenamed={onRenamed}
      />
      {originalUrl && hasOriginalBlob ? (
        <Button
          type="button"
          size="icon-sm"
          variant="outline"
          aria-label={i18nT("Open original")}
          asChild
        >
          <a href={originalUrl} target="_blank" rel="noreferrer">
            <IconExternalLink className="h-3.5 w-3.5" />
          </a>
        </Button>
      ) : null}
      {isSpreadsheetSource ? (
        <Button
          type="button"
          size="sm"
          onClick={onOpenWorkbook}
          disabled={!projectId || !assetId || openingWorkbook}
        >
          {openingWorkbook ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <SpreadsheetLogo className="h-3.5 w-3.5" />
          )}{" "}
          {i18nRich("Open workbook")}
        </Button>
      ) : (
        <Button
          type="button"
          size="sm"
          onClick={onOpenEditor}
          disabled={!projectId || !assetId || openingEditor}
        >
          {openingEditor ? (
            <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <IconEdit className="h-3.5 w-3.5" />
          )}{" "}
          {i18nRich("Open editor")}
        </Button>
      )}
      <CitationButton citingAsset={{ kind: "document", id: assetId }} />
      <BundleExportButton asset={{ kind: "document", id: assetId }} />
      <AssetShareButton kind="document" assetId={assetId} />
    </ActionTooltipGroup>
  );
}
