import { useState } from "react";
import { IconApps } from "@tabler/icons-react";

import { cn } from "@/lib/utils";

/**
 * A listing screenshot at a fixed 16:10 frame, showing the top of the app.
 * Without an image, or when it fails to load, the frame shows the app mark and
 * the template's name instead, so a card never shows a broken image.
 */
export function TemplateCover({
  src,
  name,
  alt,
  className,
}: {
  /** ``null`` when the template has no screenshot. */
  src: string | null;
  name: string;
  alt: string;
  className?: string;
}) {
  const [failed, setFailed] = useState<string | null>(null);
  const showImage = src !== null && failed !== src;
  return (
    <div
      className={cn(
        "relative aspect-[16/10] w-full overflow-hidden bg-muted",
        className,
      )}
    >
      {showImage ? (
        <img
          src={src}
          alt={alt}
          loading="lazy"
          decoding="async"
          // A drag starts from the card or tile around the image, never the
          // image file itself.
          draggable={false}
          onError={() => setFailed(src)}
          className="size-full object-cover object-top"
        />
      ) : (
        <div className="flex size-full flex-col items-center justify-center gap-2 px-4 text-center text-muted-foreground">
          <IconApps size={28} stroke={1.5} aria-hidden />
          <span className="break-words [overflow-wrap:anywhere] text-label font-medium">
            {name}
          </span>
        </div>
      )}
    </div>
  );
}
