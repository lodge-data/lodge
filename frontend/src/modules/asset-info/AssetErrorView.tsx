import { useMemo } from "react";
import { useI18n } from "@/lib/i18n";
import { useHeldItems } from "@/modules/admin/dataAccess/useHeldItems";
import { ErrorView } from "./AssetInfoLayout";

/**
 * An asset page that could not load. An item hidden until someone confirms a
 * sheet change reads as "not found", so for people who may see access
 * settings this says so, and where to confirm it, instead.
 */
export function AssetErrorView({
  projectId,
  kind,
  assetId,
  message,
}: {
  projectId: string | undefined;
  kind: string;
  assetId: string | undefined;
  message: string;
}) {
  const { t: i18nT } = useI18n();
  const ids = useMemo(() => (assetId ? [assetId] : []), [assetId]);
  const held = useHeldItems(projectId ?? null, kind, ids);
  return (
    <ErrorView
      message={
        assetId && held.has(assetId)
          ? i18nT(
              "This is hidden until someone confirms a change to the sheet that decides who can see it. A project admin can confirm it in the hidden records box on the project's Home page.",
            )
          : message
      }
    />
  );
}
