import { cn } from "@/lib/utils";

interface BrandProps {
  /** Which composition to render. ``"icon"`` is the bare mark for
   * collapsed sidebars + favicons, ``"wordmark"`` is the typeset name
   * alone, ``"name-logo"`` puts the icon next to the wordmark on a
   * single line, ``"stacked"`` stacks the icon above the wordmark
   * for the login card. */
  variant?: "icon" | "wordmark" | "name-logo" | "stacked";
  className?: string;
  alt?: string;
}

/** Brand component — the single source of truth for the Lodge
 * mark + wordmark across every surface (sidebars, login, favicon
 * fallback). A themed asset pair swaps via Tailwind's dark-mode
 * classes so the brand stays legible against either surface. */
export function Brand({
  variant = "name-logo",
  className,
  alt = "Lodge",
}: BrandProps) {
  const meta = ASSETS[variant];
  const lightSrc = `/branding/${meta.file}.${meta.format}`;
  const darkFile = meta.darkFile ?? `${meta.file}-dark`;
  const darkFormat = meta.darkFormat ?? meta.format;
  const darkSrc = `/branding/${darkFile}.${darkFormat}`;

  return (
    <>
      <img
        src={lightSrc}
        alt={alt}
        width={meta.width}
        height={meta.height}
        className={cn("block dark:hidden", className)}
        draggable={false}
      />
      <img
        src={darkSrc}
        alt={alt}
        width={meta.width}
        height={meta.height}
        className={cn("hidden dark:block", className)}
        draggable={false}
        aria-hidden="true"
      />
    </>
  );
}

/** Intrinsic dimensions of each variant's SVG. Kept so the browser
 * reserves the correct aspect ratio before the SVG fetch resolves,
 * eliminating CLS. */
const ASSETS: Record<
  NonNullable<BrandProps["variant"]>,
  {
    file: string;
    width: number;
    height: number;
    format: "png" | "svg";
    darkFile?: string;
    darkFormat?: "png" | "svg";
  }
> = {
  icon: {
    file: "lodge-icon",
    darkFile: "lodge-icon-white",
    width: 512,
    height: 512,
    format: "png",
  },
  wordmark: { file: "lodge-wordmark", width: 1000, height: 300, format: "svg" },
  "name-logo": {
    file: "lodge-horizontal",
    darkFile: "lodge-horizontal-white",
    width: 1200,
    height: 400,
    format: "png",
  },
  stacked: {
    file: "lodge-stacked",
    darkFile: "lodge-stacked-white",
    width: 1600,
    height: 1600,
    format: "png",
  },
};
