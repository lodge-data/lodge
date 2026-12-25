import {
  assetInfoLoadingProfileForPath,
  type AssetInfoLoadingProfile,
} from "./assetInfoLoadingProfiles";
import { LoadingView } from "@/modules/asset-info/AssetInfoSkeletons";
import { useI18n } from "@/lib/i18n";

function currentAssetInfoLoadingProfile(): AssetInfoLoadingProfile {
  return assetInfoLoadingProfileForPath(window.location.pathname);
}

export function AssetInfoRouteFallbackSkeleton() {
  const { t: i18nT } = useI18n();
  const profile = currentAssetInfoLoadingProfile();
  return (
    <LoadingView
      label={i18nT(profile.label)}
      titleWidth={profile.titleWidth}
      subtitleWidth={profile.subtitleWidth}
      actionCount={profile.actionCount}
      headerActions="actions"
      sections={profile.sections}
    />
  );
}
