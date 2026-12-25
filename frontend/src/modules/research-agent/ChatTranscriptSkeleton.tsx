import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/lib/i18n";

/**
 * Placeholder transcript shown while a conversation's messages are fetched.
 *
 * The shape mirrors {@link MessageBubble}: user turns are right-aligned
 * capped at 80% width with the tinted bubble treatment, assistant turns are
 * full-bleed prose lines. Matching that geometry is the whole point -- the
 * transcript that replaces this lands in the same place rather than shoving
 * the composer around.
 */

/** Line widths per assistant turn, so the fake prose does not read as a grid. */
const ASSISTANT_TURNS: readonly (readonly string[])[] = [
  ["w-[92%]", "w-[78%]", "w-[85%]"],
  ["w-[88%]", "w-[64%]"],
  ["w-[95%]", "w-[81%]", "w-[70%]", "w-[46%]"],
] as const;

/** Widths for the user turn that precedes each assistant turn. */
const USER_TURN_WIDTHS = ["w-40", "w-56", "w-32"] as const;

export function ChatTranscriptSkeleton({
  centered = false,
}: {
  /** Mirrors the chat panel's centred reading column. */
  centered?: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      role="status"
      aria-label={i18nT("Loading conversation")}
      data-testid="chat-transcript-skeleton"
      className={`min-w-0 space-y-6 py-2 ${centered ? "mx-auto max-w-3xl" : ""}`}
    >
      {ASSISTANT_TURNS.map((lines, turn) => (
        <div key={turn} className="min-w-0 space-y-3">
          <div className="flex min-w-0 justify-end">
            {/* Tinted rather than neutral: a user turn is a solid primary
                bubble once it lands, and without the tint the placeholder
                reads as one more prose line instead of a turn boundary. */}
            <Skeleton
              className={`h-8 max-w-[80%] rounded-lg bg-primary/25 ${USER_TURN_WIDTHS[turn]}`}
            />
          </div>
          <div className="min-w-0 space-y-2">
            {lines.map((width, index) => (
              <Skeleton key={`${turn}-${index}`} className={`h-3 ${width}`} />
            ))}
          </div>
        </div>
      ))}
      <span className="sr-only">{i18nT("Loading conversation")}</span>
    </div>
  );
}
