import {
  IconChecklist,
  IconLink,
  IconMap,
  IconMathFunction,
  IconSitemap,
  IconVectorTriangle,
} from "@tabler/icons-react";
import type { ComponentType } from "react";
import type { ShellIconProps } from "@/components/layout/ShellIcons";
import type { PillTone } from "@/components/ui/pill-tones";
import { PILL_FIELD_CLASS } from "@/components/ui/search-field";
import { cn } from "@/lib/utils";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { ProjectBranchChange } from "./api";

type KindIcon = ComponentType<ShellIconProps>;

/**
 * Ontology and runtime records a branch can change that are not Library
 * assets, so the shared asset meta has no glyph for them.
 */
const NON_ASSET_ICONS: Record<string, KindIcon> = {
  entity_type: IconSitemap,
  relationship: IconLink,
  relationship_type: IconVectorTriangle,
  operational_rule: IconChecklist,
  agent_task: IconChecklist,
  function: IconMathFunction,
  site_model: IconMap,
};

const NEUTRAL_DISC = "bg-muted text-muted-foreground";

/**
 * The glyph and tinted disc for a changed resource: the same icon and
 * colour the kind has in Library, or a neutral disc for non-asset records.
 */
export function changeKindVisual(kind: string): {
  Icon: KindIcon;
  discClass: string;
} {
  const nonAsset = NON_ASSET_ICONS[kind];
  if (nonAsset) return { Icon: nonAsset, discClass: NEUTRAL_DISC };
  const meta = getAssetKindMeta(kind);
  return {
    Icon: meta.Icon,
    discClass: `${meta.accentBgClass} ${meta.accentTextClass}`,
  };
}

/** Tint per change state: new work green, edits amber, removals red. */
export const CHANGE_STATE_TONES: Record<
  ProjectBranchChange["state"],
  PillTone
> = {
  untracked: "good",
  modified: "warn",
  deleted: "danger",
  staged: "accent",
  committed: "neutral",
};

/** Tint per branch lifecycle status. */
export function branchStatusTone(status: string): PillTone {
  if (status === "active") return "good";
  if (status === "merged") return "accent";
  if (status === "merging" || status === "deleting") return "warn";
  if (status === "failed") return "danger";
  return "neutral";
}

/** A compact pill-shaped field for the review's filter and commit inputs. */
export const PILL_FIELD = cn(PILL_FIELD_CLASS, "h-7 min-w-0 text-label");
