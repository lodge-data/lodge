import {
  createElement,
  useCallback,
  useEffect,
  useState,
  type ComponentType,
} from "react";

import { apiFetchStream, BASE_URL } from "@/api/client";
import { cn } from "@/lib/utils";
import type { ShellIconProps } from "@/components/layout/ShellIcons";
import { defineSourceText } from "@/lib/i18n";


/**
 * An asset's own picture, or its kind mark when it has none.
 *
 * One or the other, never both. The kind is already written in text everywhere
 * this appears -- the row subtitle, the inspector header -- so replacing the
 * glyph loses nothing, and stacking a kind badge on the corner of a photo is
 * the clutter that makes these systems look cheap.
 *
 * The two states are deliberately different shapes: a picture fills its slot
 * as a tile, a kind mark stays a bare glyph. You can always tell which you are
 * looking at without reading anything.
 */
export interface AssetAvatarProps {
  /** Serve URL from the asset descriptor, or null when the asset has none. */
  avatarUrl?: string | null;
  /** Kind mark to fall back to. Omit on surfaces that would rather show
   *  nothing than a generic glyph -- a detail-panel header, say, where an
   *  empty box would be worse than no box. */
  Icon?: ComponentType<ShellIconProps>;
  /** Rendered size in pixels. Drives both states so they occupy the same box. */
  size?: number;
  /** Accessible name; usually the asset's name. */
  alt?: string;
  className?: string;
}

interface AvatarImageProps {
  avatarUrl: string;
  protectedAvatar: boolean;
  size: number;
  alt?: string;
  className?: string;
  onFailure: () => void;
}

function AvatarImage({
  avatarUrl,
  protectedAvatar,
  size,
  alt,
  className,
  onFailure,
}: AvatarImageProps) {
  const [resolvedUrl, setResolvedUrl] = useState<string | null>(
    protectedAvatar ? null : avatarUrl,
  );

  useEffect(() => {
    if (!protectedAvatar) return;

    const controller = new AbortController();
    let objectUrl: string | null = null;
    const assetPath = avatarUrl.slice(avatarUrl.indexOf("/assets/"));
    void apiFetchStream(assetPath, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error(defineSourceText("Avatar request failed ({value0})", { value0: response.status }));
        }
        objectUrl = URL.createObjectURL(await response.blob());
        setResolvedUrl(objectUrl);
      })
      .catch((error: unknown) => {
        if (error instanceof DOMException && error.name === "AbortError") return;
        onFailure();
      });

    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [avatarUrl, onFailure, protectedAvatar]);

  if (!resolvedUrl) return null;
  return (
    <img
      src={resolvedUrl}
      alt={alt ?? ""}
      width={size}
      height={size}
      loading="lazy"
      decoding="async"
      onError={onFailure}
      className={cn(
        "shrink-0 rounded-[3px] border border-border object-cover",
        className,
      )}
      style={{ width: size, height: size }}
      data-testid="asset-avatar-image"
    />
  );
}

export function AssetAvatar({
  avatarUrl,
  Icon,
  size = 28,
  alt,
  className,
}: AssetAvatarProps) {
  // A stored image can still 404 -- the row survived a storage sweep, or the
  // bound property pointed at a link that has since rotted. Falling back to
  // the kind mark keeps the asset legible instead of leaving a broken frame.
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const handleFailure = useCallback(() => {
    setFailedUrl(avatarUrl ?? null);
  }, [avatarUrl]);

  if (avatarUrl && failedUrl !== avatarUrl) {
    const protectedAvatar =
      avatarUrl.startsWith(`${BASE_URL}/assets/`) ||
      avatarUrl.startsWith("/api/assets/");
    return (
      <AvatarImage
        key={avatarUrl}
        avatarUrl={avatarUrl}
        protectedAvatar={protectedAvatar}
        size={size}
        alt={alt}
        className={className}
        onFailure={handleFailure}
      />
    );
  }

  if (!Icon) return null;
  return createElement(Icon, {
    className: cn("shrink-0", className),
    size,
    "aria-hidden": true,
  });
}
