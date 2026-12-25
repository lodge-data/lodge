import type { ComponentType } from "react";

import type { ShellIconProps } from "@/components/layout/ShellIcons";
import { AssetAvatar } from "./AssetAvatar";
import { avatarUrlFor } from "./avatarApi";

/**
 * An entity's picture, for surfaces holding an entity id rather than a full
 * asset descriptor -- today just the network detail panel.
 *
 * The serve URL is derived from the id, so this costs one image request that
 * either succeeds or 404s, and renders nothing when the entity has no picture.
 * That is only acceptable one at a time: anything rendering a *list* should
 * batch `avatar_url` onto its payload and use {@link AssetAvatar} directly,
 * which is what the workspace listing, lineage graph, and operations panel do.
 */
export interface EntityAvatarProps {
  entityId: string;
  /** Drawn when the entity has no picture, usually its type's mark. */
  Icon?: ComponentType<ShellIconProps>;
  name?: string;
  size?: number;
  className?: string;
}

export function EntityAvatar({
  entityId,
  Icon,
  name,
  size = 36,
  className,
}: EntityAvatarProps) {
  return (
    <AssetAvatar
      avatarUrl={avatarUrlFor("entity", entityId)}
      Icon={Icon}
      size={size}
      alt={name}
      className={className}
    />
  );
}
