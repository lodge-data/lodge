import { BrandedLogo } from "@/components/BrandedLogo";
import { defineSourceText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import "./LodgeLoadingScreen.css";

/**
 * Full-surface wait state for app boot and project branch changes.
 * The visual is wordless because this transition appears often enough that
 * explanatory copy becomes noise rather than reassurance.
 */
export function LodgeLoadingScreen({
  label = defineSourceText("Loading"),
  className,
}: {
  label?: string;
  className?: string;
}) {
  return (
    <div
      role="status"
      aria-label={label}
      data-testid="lodge-loading-screen"
      className={cn(
        "lodge-loading-surface flex min-h-screen w-full items-center justify-center bg-background",
        className,
      )}
    >
      <div className="lodge-loader-stage lodge-loader-mosaic" aria-hidden>
        {[0, 1, 2, 3].map((index) => (
          <span key={index} className="lodge-loader-tile" data-index={index} />
        ))}
        <span className="lodge-loader-mark">
          <BrandedLogo
            className="size-8 object-contain"
            fallbackClassName="size-8"
          />
        </span>
      </div>
    </div>
  );
}
