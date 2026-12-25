import { ShellPhotoIcon } from "@/components/layout/ShellIcons";
import { defineSourceText, useI18n } from "@/lib/i18n";

/**
 * Inline strip of rendered deliverable evidence, shown prominently in the chat
 * stream the way ChatGPT shows images it produced. For decks, the first image
 * can be a contact sheet of the whole deck followed by full-size slide previews.
 * Horizontally scrollable so the strip keeps a fixed height in the dense
 * workbench layout.
 *
 * The page data URLs are extracted from message blocks by `latestPagePreviews`
 * in `ChatActivityModel`.
 */
export function RenderedPagesStrip({
  pages,
  label = defineSourceText("Rendered evidence"),
}: {
  pages: string[];
  label?: string;
}) {
  const { t: i18nT } = useI18n();
  if (pages.length === 0) return null;
  return (
    <div className="rounded-md border border-border/50 bg-muted/20 p-2">
      <div className="mb-1.5 flex items-center gap-1.5 text-caption font-medium uppercase tracking-wide text-muted-foreground">
        <ShellPhotoIcon className="h-3.5 w-3.5" aria-hidden />
        {label}
      </div>
      <div className="flex gap-2 overflow-x-auto pb-1">
        {pages.map((src, i) => (
          <img
            key={i}
            src={src}
            alt={i18nT("Rendered evidence {value0}", { value0: i + 1 })}
            loading="lazy"
            className="h-64 w-auto shrink-0 rounded border border-border bg-white object-contain shadow-sm"
          />
        ))}
      </div>
    </div>
  );
}
