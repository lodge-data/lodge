import { IconLoader2 } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { ActionTooltipGroup } from "./AssetInfoActionTooltips";
import { AssetRenameButton } from "@/modules/asset-info/AssetRenameButton";
import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";
import { AssetShareButton } from "@/modules/members/AssetShareButton";
import { ASSET_KIND_LOGOS } from "@/modules/workspace/runtimeLogos";
import { useI18n } from "@/lib/i18n";

interface DataTableInfoActionsProps {
  projectId: string | undefined;
  assetId: string | undefined;
  currentName: string;
  openingSpreadsheet: boolean;
  onOpenSpreadsheet: () => void;
  onRenamed: () => void;
}

export function DataTableInfoActions({
  projectId,
  assetId,
  currentName,
  openingSpreadsheet,
  onOpenSpreadsheet,
  onRenamed,
}: DataTableInfoActionsProps) {
  const { rich: i18nRich } = useI18n();
  const SpreadsheetLogo = ASSET_KIND_LOGOS.spreadsheet_workspace;
  return (
    <ActionTooltipGroup>
      <AssetRenameButton
        kind="datatable"
        assetId={assetId}
        currentName={currentName}
        onRenamed={onRenamed}
      />
      <Button
        variant="outline"
        size="sm"
        onClick={onOpenSpreadsheet}
        disabled={openingSpreadsheet || !projectId}
        data-testid="open-in-spreadsheet"
      >
        {openingSpreadsheet ? (
          <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <SpreadsheetLogo className="h-3.5 w-3.5" />
        )}{" "}
        {i18nRich("Open in spreadsheet")}
      </Button>
      <CitationButton citingAsset={{ kind: "datatable", id: assetId }} />
      <BundleExportButton asset={{ kind: "datatable", id: assetId }} />
      <AssetShareButton kind="datatable" assetId={assetId} />
    </ActionTooltipGroup>
  );
}
