import { IconDownload } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { BundleExportButton } from "@/modules/lineage/BundleExportButton";
import { CitationButton } from "@/modules/lineage/CitationButton";
import { AssetShareButton } from "@/modules/members/AssetShareButton";
import { useI18n } from "@/lib/i18n";

interface FileInfoActionsProps {
  assetId: string | undefined;
  downloadUrl: string | null;
  hasBlob: boolean;
}

export function FileInfoActions({
  assetId,
  downloadUrl,
  hasBlob,
}: FileInfoActionsProps) {
  const { t: i18nT } = useI18n();
  return (
    <>
      {downloadUrl && hasBlob ? (
        <Button type="button" size="sm" asChild>
          <a href={downloadUrl}>
            <IconDownload className="h-3.5 w-3.5" />
            {i18nT("Download")}
          </a>
        </Button>
      ) : null}
      <CitationButton citingAsset={{ kind: "file", id: assetId }} />
      <BundleExportButton asset={{ kind: "file", id: assetId }} />
      <AssetShareButton kind="file" assetId={assetId} />
    </>
  );
}
