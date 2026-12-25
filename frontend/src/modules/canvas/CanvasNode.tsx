import type { CSSProperties, ReactNode } from "react";

import { cn } from "@/lib/utils";

import type { CanvasStatus, CanvasTone } from "./canvasTokens";
import { toneForStatus } from "./canvasTokens";

/** Statuses that mean "work is happening", so the status dot pulses. */
const LIVE_STATUSES: ReadonlySet<CanvasStatus> = new Set(["running"]);

function toneVariable(tone: CanvasTone): string {
  return `var(--canvas-tone-${tone})`;
}

export interface CanvasNodeProps {
  /** What the node *is*: drives the rail colour when no `railColor` is given. */
  tone?: CanvasTone;
  /**
   * Explicit rail colour, for canvases that colour by type rather than by
   * role -- an asset kind, a workflow node type. Wins over `tone`. Pass a
   * value from {@link hueColor} so the palette stays shared.
   */
  railColor?: string;
  /** Machine vocabulary for the kind -- "EXTRACT", "DATATABLE", "ACTION". */
  eyebrow?: ReactNode;
  /** The human name of the thing. */
  title: ReactNode;
  /** One line of detail beneath the title. */
  subtitle?: ReactNode;
  /** Run state, shown as a dot plus label opposite the eyebrow. */
  status?: CanvasStatus;
  /** Label for the status; defaults to the status itself. */
  statusLabel?: ReactNode;
  /** Leading glyph, typically the asset-kind or entity-type icon. */
  icon?: ReactNode;
  /** Trailing chip on the eyebrow row. */
  badge?: ReactNode;
  /** Anything below the header: state pills, output chips, port legends. */
  children?: ReactNode;
  selected?: boolean;
  /** Dims and dashes the shell, for nodes that are placeholders or redacted. */
  muted?: boolean;
  width?: number;
  onClick?: () => void;
  /**
   * Render the interactive shell as a div with `role="button"` instead of a
   * real button. Needed only when the node body contains its own controls,
   * since a button cannot nest a button.
   */
  nestsControls?: boolean;
  className?: string;
  style?: CSSProperties;
  /** `title` attribute for the name, so the full text is hoverable when truncated. */
  title_?: string;
  /**
   * Wrap the title onto as many lines as it needs instead of truncating it.
   * The caller must size the node to fit, since the shell then grows taller.
   */
  wrapTitle?: boolean;
  ariaLabel?: string;
  /** Test and state hooks pass straight through to the shell element. */
  [dataAttribute: `data-${string}`]: unknown;
}

/**
 * The shared node shell: a rail, a header, and a slot.
 *
 * Every canvas node in Lodge is this shape. Callers supply vocabulary and body
 * content; the shell owns the rail, the micro-label typography, the selected
 * state, and the focus ring, so the three canvases cannot drift apart.
 *
 * Rendered as a button when `onClick` is given so the node is reachable by
 * keyboard; as a plain div otherwise, since a non-interactive node should not
 * appear in the tab order.
 */
export function CanvasNode({
  tone = "neutral",
  railColor,
  eyebrow,
  title,
  subtitle,
  status,
  statusLabel,
  icon,
  badge,
  children,
  selected = false,
  muted = false,
  width,
  onClick,
  nestsControls = false,
  className,
  style,
  title_,
  wrapTitle = false,
  ariaLabel,
  ...rest
}: CanvasNodeProps) {
  const statusTone = toneForStatus(status);
  const content = (
    <>
      {(eyebrow || status || badge) && (
        <div className="mb-1.5 flex items-center gap-2">
          {eyebrow ? <span className="canvas-node-eyebrow">{eyebrow}</span> : null}
          <span className="min-w-0 flex-1" />
          {badge}
          {status ? (
            <span
              className="canvas-node-status"
              data-pulse={LIVE_STATUSES.has(status) ? "true" : undefined}
              style={{ "--canvas-status-tone": toneVariable(statusTone) } as CSSProperties}
            >
              {statusLabel ?? status}
            </span>
          ) : null}
        </div>
      )}
      <div className="flex items-start gap-2">
        {icon ? <span className="mt-px shrink-0">{icon}</span> : null}
        <div className="min-w-0 flex-1">
          <div
            className={cn(
              "canvas-node-title",
              wrapTitle ? "[overflow-wrap:anywhere]" : "truncate",
            )}
            title={title_}
          >
            {title}
          </div>
          {subtitle ? <div className="canvas-node-subtitle truncate">{subtitle}</div> : null}
        </div>
      </div>
      {children ? <div className="mt-2.5">{children}</div> : null}
    </>
  );

  const shellStyle: CSSProperties = {
    ...style,
    ...({ "--canvas-node-tone": railColor ?? toneVariable(tone) } as CSSProperties),
    ...(width ? { width } : null),
  };

  const shared = {
    className: cn("canvas-node", className),
    "data-selected": selected ? "true" : undefined,
    "data-muted": muted ? "true" : undefined,
    "data-status": status,
    style: shellStyle,
    "aria-label": ariaLabel,
    ...rest,
  };

  if (!onClick) {
    return <div {...shared}>{content}</div>;
  }

  if (nestsControls) {
    return (
      <div
        role="button"
        tabIndex={0}
        onClick={onClick}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onClick();
          }
        }}
        {...shared}
      >
        {content}
      </div>
    );
  }

  return (
    <button type="button" onClick={onClick} {...shared}>
      {content}
    </button>
  );
}

/**
 * A chip for the node body: state names, output labels, counts.
 *
 * `color` accepts a caller-supplied hex (operations state colours are
 * user-defined) and falls back to the neutral chip when absent or malformed.
 */
export function CanvasChip({
  children,
  color,
  tone,
  className,
}: {
  children: ReactNode;
  color?: string | null;
  tone?: CanvasTone;
  className?: string;
}) {
  const hex = normalizeHexColor(color);
  const style: CSSProperties | undefined = hex
    ? { borderColor: hex, backgroundColor: `${hex}22`, color: hex }
    : tone
      ? {
          borderColor: `color-mix(in oklab, ${toneVariable(tone)} 45%, transparent)`,
          backgroundColor: `color-mix(in oklab, ${toneVariable(tone)} 12%, transparent)`,
          color: toneVariable(tone),
        }
      : undefined;
  return (
    <span
      className={cn(
        "inline-flex max-w-full items-center rounded-[2px] border border-border bg-muted px-1.5 py-0.5",
        "font-mono text-[9.5px] uppercase tracking-[0.08em] text-muted-foreground",
        className,
      )}
      style={style}
    >
      <span className="truncate">{children}</span>
    </span>
  );
}

function normalizeHexColor(color?: string | null): string | null {
  const value = color?.trim();
  return value && /^#[0-9a-f]{6}$/i.test(value) ? value : null;
}
