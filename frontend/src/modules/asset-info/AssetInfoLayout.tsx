import { useAssetTabTitle } from "@/modules/library-tabs/AssetTabContext";
import {
  lazy,
  Suspense,
  useEffect,
  useState,
  type ComponentProps,
  type ReactNode,
} from "react";
import { ShellArrowLeftIcon } from "@/components/layout/ShellIcons";
import { handoffWheelAtBoundary } from "@/lib/scrollChain";
import { cn } from "@/lib/utils";
import { useAppNavigationHistory } from "@/modules/navigation/AppNavigationHistory";
import type { AssetKind } from "@/modules/workspace/api";
import type { AssetInfoLoadingProfile } from "@/components/layout/assetInfoLoadingProfiles";
import { AssetInfoHeaderToolsContext } from "./AssetInfoHeaderToolsContext";
import { AssetInfoActionSkeleton, AssetInfoLoadingTitle } from "./AssetInfoSkeletons";
import { defineSourceText, useI18n } from "@/lib/i18n";

export {
  AssetInfoSectionSkeleton,
  AssetInfoToolSkeleton,
  LoadingView,
} from "./AssetInfoSkeletons";

const UUID_PATTERN =
  /\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b/gi;

const LazyActionTooltipGroup = lazy(() =>
  import("./AssetInfoActionTooltips").then((module) => ({
    default: module.ActionTooltipGroup,
  })),
);

function humanizeIdentifierText(value: string): string {
  return value
    .replace(new RegExp(`${UUID_PATTERN.source}:`, "gi"), "")
    .replace(/\bthreads:[A-Za-z0-9_-]+(?:\.txt)?\b/g, "Gmail thread")
    .replace(UUID_PATTERN, "Connector");
}

interface AssetInfoLayoutProps {
  kind: AssetKind;
  projectId: string | undefined;
  title: string;
  subtitle?: string | null;
  /** Optional action buttons rendered right-aligned in the hero
   * (Share, Open editor, Open in spreadsheet, etc.). Hero owns the
   * positioning so the page body stays clean. */
  actions?: ReactNode;
  /** While the asset's own record loads, the header shows this profile's
   * placeholders. The body still renders, so sections that need only the
   * asset id start their reads at once instead of after the record. */
  loading?: AssetInfoLoadingProfile;
  children: ReactNode;
}

/** Shared shell for asset detail pages.
 *
 * Compared to the older single-line header + inline `<dl>`:
 * - The title gets real visual weight (size + breathing room).
 * - Kind reads as a refined colored-dot + label, not a pill badge.
 * - Actions move out of the page body into the hero — page content
 *   gets the full width for cards and sections.
 * - The facts strip absorbs the high-level metadata that used to
 *   compete with everything else in a definition list.
 */
export function AssetInfoLayout({
  projectId,
  title,
  subtitle,
  actions,
  loading,
  children,
}: AssetInfoLayoutProps) {
  const { t: i18nT } = useI18n();
  const [headerToolsTarget, setHeaderToolsTarget] =
    useState<HTMLDivElement | null>(null);
  useAssetTabTitle(loading ? "" : i18nT("{value0} info", { value0: title }));
  const backHref = projectId
    ? `/projects/${projectId}/workspace`
    : "/artifacts";
  const { previousEntry, goBack, setCurrentLabel } = useAppNavigationHistory();
  useEffect(() => {
    if (!loading) setCurrentLabel(title);
  }, [loading, setCurrentLabel, title]);
  const backLabel = previousEntry
    ? previousEntry.label
    : defineSourceText("Workspace");
  const headerActions = loading ? (
    <AssetInfoActionSkeleton count={loading.actionCount} primaryWidth="w-20" />
  ) : actions ? (
    <Suspense
      fallback={
        <div className="flex shrink-0 items-center gap-1">{actions}</div>
      }
    >
      <LazyActionTooltipGroup>{actions}</LazyActionTooltipGroup>
    </Suspense>
  ) : null;

  return (
    <AssetInfoHeaderToolsContext.Provider value={headerToolsTarget}>
      <div className="flex h-full flex-col">
        <header className="border-b">
          <div className="mx-auto flex min-h-10 w-full max-w-[1600px] items-center gap-1.5 px-2 py-1 sm:px-3">
            <nav
              className="flex min-w-0 shrink-0 items-center gap-1"
              aria-label={i18nT("Page history")}
            >
              <button
                type="button"
                onClick={() => goBack(backHref)}
                aria-label={i18nT("Back to {value0}", { value0: backLabel })}
                title={i18nT("Back to {value0}", { value0: backLabel })}
                className="text-muted-foreground hover:text-foreground inline-flex size-7 items-center justify-center rounded-sm border border-transparent hover:border-border"
                data-testid="asset-info-back"
              >
                <ShellArrowLeftIcon className="h-3.5 w-3.5" />
              </button>
            </nav>
            {loading ? (
              <AssetInfoLoadingTitle
                label={i18nT(loading.label)}
                titleWidth={loading.titleWidth}
                subtitleWidth={loading.subtitleWidth}
              />
            ) : (
              <div className="flex min-w-0 flex-1 items-center gap-1.5">
                <h1
                  className="min-w-0 truncate text-sm font-semibold"
                  data-testid="asset-info-title"
                  title={title}
                >
                  {title}
                </h1>
                {subtitle ? (
                  <span
                    className="text-muted-foreground hidden max-w-[26rem] truncate text-xs xl:inline"
                    title={subtitle}
                  >
                    {subtitle}
                  </span>
                ) : null}
              </div>
            )}
            <div
              ref={setHeaderToolsTarget}
              className="flex shrink-0 items-center justify-end gap-1"
            />
            {headerActions ? (
              <div className="flex shrink-0 items-center justify-end gap-1">
                {headerActions}
              </div>
            ) : null}
          </div>
        </header>
        <div className="ph-no-capture @container min-h-0 min-w-0 flex-1 overflow-auto">
          <div className="mx-auto grid w-full max-w-[1600px] grid-cols-1 items-start gap-x-5 gap-y-3 px-3 py-3 sm:px-5 xl:grid-cols-2 lg:px-6">
            {children}
          </div>
        </div>
      </div>
    </AssetInfoHeaderToolsContext.Provider>
  );
}

interface AssetInfoSectionProps extends Omit<
  ComponentProps<"section">,
  "title"
> {
  title?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
  contentClassName?: string;
}

export function AssetInfoSection({
  title,
  icon,
  action,
  children,
  className,
  contentClassName,
  ...props
}: AssetInfoSectionProps) {
  return (
    <section
      className={cn(
        "@container min-w-0 border-t border-border/80 pt-1.5",
        className,
      )}
      {...props}
    >
      {title || action ? (
        <header className="mb-1 flex min-h-5 items-center justify-between gap-2">
          {title ? (
            <h2 className="flex min-w-0 items-center gap-1.5 text-xs font-semibold leading-none">
              {icon}
              <span className="min-w-0 truncate">{title}</span>
            </h2>
          ) : (
            <span />
          )}
          {action ? (
            <div className="flex shrink-0 items-center gap-1.5">{action}</div>
          ) : null}
        </header>
      ) : null}
      <div
        onWheel={handoffWheelAtBoundary}
        className={cn(
          "min-w-0 max-h-[min(32rem,65vh)] overflow-auto pr-1",
          contentClassName,
        )}
      >
        {children}
      </div>
    </section>
  );
}

export interface PropertiesCardField {
  label: string;
  value: ReactNode;
  /** When true, the value uses a monospace font + smaller size. */
  mono?: boolean;
  /** When true, the value spans the full width below the label
   * instead of sitting in the right-hand column. Use for long-form
   * values (paragraphs, lists, tables, nested structures). */
  span?: boolean;
}

interface PropertiesCardProps {
  title?: string;
  fields: PropertiesCardField[];
  /** Optional action(s) in the card header, right-aligned. */
  action?: ReactNode;
  /** Extra content rendered below the field grid — useful for
   * embedded previews (e.g. a PDF iframe, a schema table). */
  children?: ReactNode;
  /** Extra className on the outer Card. */
  className?: string;
}

/** Renders fields in a labeled workbench section (label on
 * the left, value on the right). Long-form values can opt into
 * full-width with `span: true`, so a list of properties doesn't have
 * to wedge into a 160px right-hand column.
 *
 * Skipped entirely when `fields` is empty AND `children` is empty —
 * callers can chain optional fields without conditional rendering. */
export function PropertiesCard({
  title,
  fields,
  action,
  children,
  className,
}: PropertiesCardProps) {
  if (fields.length === 0 && !children) return null;
  return (
    <AssetInfoSection title={title} action={action} className={className}>
      {fields.length > 0 ? (
        <dl className="grid grid-cols-[6rem_minmax(0,1fr)] gap-x-3 gap-y-1.5 @[48rem]:grid-cols-[100px_minmax(0,1fr)_100px_minmax(0,1fr)]">
          {fields.map((f, i) => (
            <PropertyRow key={`${f.label}-${i}`} field={f} />
          ))}
        </dl>
      ) : null}
      {children ? (
        <div className={fields.length > 0 ? "mt-3" : ""}>{children}</div>
      ) : null}
    </AssetInfoSection>
  );
}

function PropertyRow({ field }: { field: PropertiesCardField }) {
  const value =
    typeof field.value === "string"
      ? humanizeIdentifierText(field.value)
      : field.value;

  if (field.span) {
    return (
      <div className="col-span-full min-w-0">
        <dt className="text-muted-foreground text-caption font-medium">
          {field.label}
        </dt>
        <dd
          className={cn(
            "mt-1 break-words text-xs",
            field.mono && "font-mono text-label",
          )}
        >
          {value}
        </dd>
      </div>
    );
  }
  return (
    <>
      <dt className="text-muted-foreground self-baseline text-caption font-medium">
        {field.label}
      </dt>
      <dd
        className={cn(
          "min-w-0 self-baseline break-words text-xs",
          field.mono && "font-mono text-label",
        )}
      >
        {value}
      </dd>
    </>
  );
}

export function ErrorView({ message }: { message: string }) {
  return (
    <div
      className="text-destructive flex h-full items-center justify-center text-sm"
      role="alert"
      aria-live="assertive"
    >
      {message}
    </div>
  );
}
