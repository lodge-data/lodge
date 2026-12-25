import { type ReactNode } from "react";
import { Link } from "react-router-dom";
import {
  ShellFileTextIcon,
  ShellPlayerPlayIcon,
  ShellSparklesIcon,
  ShellTableIcon,
} from "@/components/layout/ShellIcons";
import { Button } from "@/components/ui/button";
import { AISettingsAction } from "@/components/AISettingsAction";
import { AssetInfoSection } from "./AssetInfoLayout";
import {
  promotedAssetDetail,
  promotedAssetPath,
  promotionActionLabel,
  promotionDescription,
  promotionResultSummary,
  promotionTarget,
} from "./filePromotion";
import { useI18n } from "@/lib/i18n";
import { useFilePromotionJob } from "./useFilePromotionJob";

interface FilePromoteSectionProps {
  projectId: string;
  fileId: string;
  contentType: string | null;
  filename: string;
  hasBlob: boolean;
  action?: ReactNode;
}

/** "Convert" section on the File info page. Visible only when the
 * file's type maps to a semantic asset kind (documents category ->
 * corpus Document, spreadsheets category -> DataTable per sheet) and
 * the original bytes are stored. On success it links to each created
 * asset's detail page. */
export function FilePromoteSection({
  projectId,
  fileId,
  contentType,
  filename,
  hasBlob,
  action,
}: FilePromoteSectionProps) {
  const { t: i18nT } = useI18n();
  const target = promotionTarget(contentType, filename);
  const conversion = useFilePromotionJob(
    projectId,
    fileId,
    target === "document",
  );
  if (!target || !hasBlob) return null;
  const { result, job } = conversion;

  return (
    <AssetInfoSection
      title={i18nT("Convert")}
      action={action}
      data-testid="file-promote-section"
    >
      <div className="flex flex-col gap-2">
        <p className="text-muted-foreground text-sm">
          {promotionDescription(target)}
        </p>
        {result ? (
          <div
            className="flex flex-col gap-1"
            data-testid="file-promote-result"
          >
            <p className="text-sm">{promotionResultSummary(result)}</p>
            <ul className="flex flex-col gap-1">
              {result.assets.map((asset) => {
                const detail = promotedAssetDetail(asset);
                const ResultIcon =
                  asset.kind === "document"
                    ? ShellFileTextIcon
                    : asset.kind === "video"
                      ? ShellPlayerPlayIcon
                      : ShellTableIcon;
                return (
                  <li key={asset.id} className="flex items-center gap-1.5">
                    <ResultIcon className="text-muted-foreground h-3.5 w-3.5 shrink-0" />
                    <Link
                      to={promotedAssetPath(projectId, asset)}
                      className="min-w-0 truncate text-sm underline-offset-2 hover:underline"
                    >
                      {asset.name}
                    </Link>
                    {detail ? (
                      <span className="text-muted-foreground shrink-0 text-xs">
                        {detail}
                      </span>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            {conversion.processing ? (
              <>
                <span className="text-sm" role="status">
                  {i18nT(
                    job?.result_details?.phase_label ?? "Processing document",
                  )}
                  {job?.result_details?.total_chunks
                    ? ` · ${job.result_details.completed_chunks ?? 0}/${job.result_details.total_chunks}`
                    : ""}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={conversion.submitting}
                  onClick={() => void conversion.cancel()}
                >
                  {i18nT("Cancel processing")}
                </Button>
              </>
            ) : (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => void conversion.submit()}
                disabled={conversion.loading || conversion.submitting}
                data-testid="file-promote-button"
              >
                <ShellSparklesIcon className="h-3.5 w-3.5" />
                {conversion.submitting
                  ? i18nT("Starting...")
                  : promotionActionLabel(target)}
              </Button>
            )}
            {job && ["failed", "cancelled"].includes(job.status) ? (
              <span className="text-sm" role="status">
                {i18nT(
                  job.error_message ??
                    "Processing cancelled. The original file is saved.",
                )}
              </span>
            ) : null}
            {job?.status === "failed" ? (
              <AISettingsAction errorCode={job.error_code} />
            ) : null}
            {conversion.error ? (
              <span className="text-destructive text-xs" role="alert">
                {i18nT(conversion.error)}
                <button className="ml-2 underline" onClick={conversion.refresh}>
                  {i18nT("Check status")}
                </button>
              </span>
            ) : null}
          </div>
        )}
      </div>
    </AssetInfoSection>
  );
}
