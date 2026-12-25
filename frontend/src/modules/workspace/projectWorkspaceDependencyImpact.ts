import { toast } from "sonner";
import {
  fetchAssetDependencyImpact,
  type AssetDescriptor,
  type DependencyImpactPreview,
} from "@/modules/workspace/api";
import type { I18nContextValue } from "@/lib/i18n";

function impactLine(
  preview: DependencyImpactPreview,
  translate: I18nContextValue["t"],
): string | null {
  const downstream = preview.downstream_summary.total_count;
  const upstream = preview.upstream_summary.total_count;
  if (downstream === 0 && upstream === 0) return null;
  const parts = [];
  if (downstream > 0) {
    parts.push(
      translate(
        "{count, plural, one {# downstream asset may be affected} other {# downstream assets may be affected}}",
        { count: downstream },
      ),
    );
  }
  if (upstream > 0) {
    parts.push(
      translate(
        "{count, plural, one {# upstream dependency is linked} other {# upstream dependencies are linked}}",
        { count: upstream },
      ),
    );
  }
  return parts.join("; ") + ".";
}

function impactNames(
  preview: DependencyImpactPreview,
  translate: I18nContextValue["t"],
): string | null {
  const names = preview.downstream
    .slice(0, 3)
    .map((node) => node.name ?? `${node.kind} ${node.id.slice(0, 8)}`);
  if (names.length === 0) return null;
  const extra = preview.downstream_summary.total_count - names.length;
  return extra > 0
    ? translate("Downstream: {names}, +{extra} more.", {
        names: names.join(", "),
        extra,
      })
    : translate("Downstream: {names}.", { names: names.join(", ") });
}

export async function dependencyDescription(
  asset: AssetDescriptor,
  action: "archive" | "delete" | "restore",
  fallback: string,
  translate: I18nContextValue["t"],
): Promise<string> {
  try {
    const preview = await fetchAssetDependencyImpact(
      asset.kind,
      asset.id,
      action,
    );
    const lines = [
      fallback,
      impactLine(preview, translate),
      impactNames(preview, translate),
    ].filter(Boolean);
    return lines.join("\n");
  } catch (err) {
    toast.error(
      err instanceof Error
        ? err.message
        : translate("Failed to load dependency impact preview"),
    );
    throw err;
  }
}
