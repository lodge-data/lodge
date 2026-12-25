import { useRef, useState, type ComponentType } from "react";
import { toast } from "sonner";

import { cn } from "@/lib/utils";
import type { ShellIconProps } from "@/components/layout/ShellIcons";
import { AssetAvatar } from "./AssetAvatar";
import { removeAssetAvatar, uploadAssetAvatar } from "./avatarApi";
import type { AssetKind } from "./api";
import { useI18n } from "@/lib/i18n";

/**
 * Set or clear an asset's picture.
 *
 * Sits on asset info pages next to the name, showing the current picture (or
 * the kind mark) as the drop target, so the control and the result are the
 * same object rather than a button that affects something elsewhere.
 */
export interface AssetAvatarControlProps {
  assetKind: AssetKind;
  assetId: string;
  avatarUrl: string | null;
  Icon: ComponentType<ShellIconProps>;
  name: string;
  size?: number;
  /** Called with the new serve URL, or null after removal. */
  onChange: (avatarUrl: string | null) => void;
  className?: string;
}

export function AssetAvatarControl({
  assetKind,
  assetId,
  avatarUrl,
  Icon,
  name,
  size = 56,
  onChange,
  className,
}: AssetAvatarControlProps) {
  const { t: i18nT } = useI18n();
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);

  async function upload(file: File) {
    setBusy(true);
    try {
      const result = await uploadAssetAvatar(assetKind, assetId, file);
      // Bust the browser cache: the serve URL is stable across replacements,
      // so without this the old picture stays on screen after a new upload.
      onChange(`${result.url}?v=${Date.now()}`);
      toast.success(i18nT("Picture updated"));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Could not set the picture"),
      );
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    try {
      await removeAssetAvatar(assetKind, assetId);
      onChange(null);
      toast.success(i18nT("Picture removed"));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Could not remove the picture"),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={cn("flex items-center gap-3", className)}>
      <button
        type="button"
        disabled={busy}
        onClick={() => inputRef.current?.click()}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          const file = event.dataTransfer.files?.[0];
          if (file) void upload(file);
        }}
        className={cn(
          "relative inline-flex items-center justify-center rounded-[3px] border border-dashed border-transparent",
          "transition-colors hover:border-border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          dragging && "selection-drop",
          busy && "opacity-60",
        )}
        style={{ width: size + 8, height: size + 8 }}
        aria-label={
          avatarUrl
            ? i18nT("Change the picture for {value0}", { value0: name })
            : i18nT("Add a picture for {value0}", { value0: name })
        }
        title={avatarUrl ? i18nT("Change picture") : i18nT("Add picture")}
      >
        <AssetAvatar avatarUrl={avatarUrl} Icon={Icon} size={size} alt={name} />
      </button>

      <div className="flex flex-col gap-1 text-xs">
        <button
          type="button"
          disabled={busy}
          onClick={() => inputRef.current?.click()}
          className="text-left text-muted-foreground hover:text-foreground disabled:opacity-60"
        >
          {avatarUrl ? i18nT("Change picture") : i18nT("Add picture")}
        </button>
        {avatarUrl ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void remove()}
            className="text-left text-muted-foreground hover:text-destructive disabled:opacity-60"
          >
            {i18nT("Remove")}
          </button>
        ) : null}
      </div>

      <input
        ref={inputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp,image/svg+xml,image/gif"
        className="hidden"
        onChange={(event) => {
          const file = event.target.files?.[0];
          // Reset so picking the same file twice still fires a change.
          event.target.value = "";
          if (file) void upload(file);
        }}
      />
    </div>
  );
}
