import { lazy, Suspense, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { ShellChevronDownIcon } from "@/components/layout/ShellIcons";
import { useAssetCitations } from "@/modules/lineage/useAssetCitations";
import type { AssetKind } from "@/modules/workspace/api";
import {
  ASSET_INFO_SECTION_REGISTRY,
  type AssetInfoSectionId,
} from "./AssetInfoCommonSectionRegistry";
import { useAssetInfoHeaderToolsTarget } from "./AssetInfoHeaderToolsContext";
import { AssetInfoToolSkeleton } from "./AssetInfoLayout";
import {
  useAssetActivityCount,
  useCustomFieldCount,
  useGlossaryToolState,
  useQualityToolState,
} from "./AssetInfoToolState";
import type { AssetInfoTab } from "./AssetInfoTabs";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

const LazyAssetActivitySection = lazy(() =>
  import("@/modules/activity/AssetActivitySection").then((module) => ({
    default: module.AssetActivitySection,
  })),
);
const LazyAssetCustomFieldsSection = lazy(() =>
  import("@/modules/custom-fields/AssetCustomFieldsSection").then((module) => ({
    default: module.AssetCustomFieldsSection,
  })),
);
const LazyAssetTermsSection = lazy(() =>
  import("@/modules/glossary/AssetTermsSection").then((module) => ({
    default: module.AssetTermsSection,
  })),
);
const LazyAssetCitationsSection = lazy(() =>
  import("@/modules/lineage/AssetCitationsSection").then((module) => ({
    default: module.AssetCitationsSection,
  })),
);
const LazyAssetLineageSection = lazy(() =>
  import("@/modules/lineage/AssetLineageSection").then((module) => ({
    default: module.AssetLineageSection,
  })),
);
const LazyAssetNoteSection = lazy(() =>
  import("@/modules/notes/AssetNoteSection").then((module) => ({
    default: module.AssetNoteSection,
  })),
);
const LazyAssetQualitySection = lazy(() =>
  import("@/modules/quality/AssetQualitySection").then((module) => ({
    default: module.AssetQualitySection,
  })),
);

interface AssetInfoCommonSectionsProps {
  projectId: string | undefined;
  assetKind: AssetKind;
  assetId: string | undefined;
  compactLineage?: boolean;
}

export function AssetInfoCommonSections({
  projectId,
  assetKind,
  assetId,
  compactLineage = false,
}: AssetInfoCommonSectionsProps) {
  const { t: i18nT } = useI18n();
  const sections = ASSET_INFO_SECTION_REGISTRY[assetKind].sections;
  const has = (section: AssetInfoSectionId) => sections.includes(section);
  const citationsState = useAssetCitations(
    assetKind,
    assetId && has("citations") ? assetId : null,
  );
  const activityCount = useAssetActivityCount(
    assetKind,
    assetId && has("activity") ? assetId : null,
  );
  const customFieldCount = useCustomFieldCount(
    projectId,
    assetKind,
    assetId && has("customFields") ? assetId : null,
  );
  const qualityData = useQualityToolState(
    assetKind,
    assetId && has("quality") ? assetId : null,
  );
  const qualityRuleCount = qualityData?.rules.length ?? null;
  const glossaryState = useGlossaryToolState(
    assetKind,
    assetId && has("terms") ? assetId : null,
  );
  const headerToolsTarget = useAssetInfoHeaderToolsTarget();
  if (!assetId || sections.length === 0) return null;
  const rawToolItems: Array<AssetToolItem | null> = [
    has("citations") && (citationsState.citations?.length ?? 0) > 0
      ? {
          id: "citations",
          label: i18nT("Citations"),
          count: citationsState.citations?.length ?? 0,
          tone: "blue",
          content: (
            <LazyToolSection>
              <LazyAssetCitationsSection
                projectId={projectId}
                assetKind={assetKind}
                assetId={assetId}
              />
            </LazyToolSection>
          ),
        }
      : null,
    has("notes")
      ? {
          id: "notes",
          label: i18nT("Notes"),
          tone: "neutral",
          content: (
            <LazyToolSection>
              <LazyAssetNoteSection
                projectId={projectId}
                assetKind={assetKind}
                assetId={assetId}
              />
            </LazyToolSection>
          ),
        }
      : null,
    has("customFields") && customFieldCount !== null
      ? {
          id: "fields",
          label: i18nT("Fields"),
          count: customFieldCount,
          tone: customFieldCount > 0 ? "blue" : "neutral",
          emptyActionLabel: customFieldCount > 0 ? undefined : "Set up",
          content:
            customFieldCount > 0 ? (
              <LazyToolSection>
                <LazyAssetCustomFieldsSection
                  projectId={projectId}
                  assetKind={assetKind}
                  assetId={assetId}
                />
              </LazyToolSection>
            ) : (
              <SetupToolPanel
                title={i18nT("No fields are configured for this asset type.")}
                body={defineSourceText(
                  "Create custom fields once, then they appear here for every matching asset.",
                )}
                href="/admin/asset-custom-fields"
                actionLabel={defineSourceText("Configure fields")}
              />
            ),
        }
      : null,
    has("quality") && qualityRuleCount !== null
      ? {
          id: "quality",
          label: i18nT("Quality"),
          count: qualityRuleCount,
          tone: qualityRuleCount > 0 ? "blue" : "neutral",
          emptyActionLabel: qualityRuleCount > 0 ? undefined : "Set up",
          content:
            qualityRuleCount > 0 ? (
              <LazyToolSection>
                <LazyAssetQualitySection
                  projectId={projectId}
                  assetKind={assetKind}
                  assetId={assetId}
                  initialData={qualityData}
                />
              </LazyToolSection>
            ) : (
              <SetupToolPanel
                title={i18nT(
                  "No quality rules are configured for this asset type.",
                )}
                body={defineSourceText(
                  "Create a rule to make this asset show pass, fail, and trend history.",
                )}
                href="/admin/quality-rules"
                actionLabel={defineSourceText("Configure quality")}
              />
            ),
        }
      : null,
    has("terms") && glossaryState.loaded
      ? {
          id: "terms",
          label: i18nT("Glossary"),
          count: glossaryState.assignedCount,
          tone: glossaryState.assignedCount > 0 ? "blue" : "neutral",
          emptyActionLabel: glossaryState.available ? undefined : "Set up",
          content: glossaryState.available ? (
            <LazyToolSection>
              <LazyAssetTermsSection
                projectId={projectId}
                assetKind={assetKind}
                assetId={assetId}
                initialData={glossaryState.data}
              />
            </LazyToolSection>
          ) : (
            <SetupToolPanel
              title={i18nT("No glossary terms exist yet.")}
              body={defineSourceText(
                "Create glossary terms first, then attach them to this asset from here.",
              )}
              href="/admin/glossary"
              actionLabel={defineSourceText("Create glossary terms")}
            />
          ),
        }
      : null,
    has("activity") && activityCount !== null && activityCount > 0
      ? {
          id: "activity",
          label: i18nT("Activity"),
          count: activityCount,
          tone: activityCount && activityCount > 0 ? "violet" : "neutral",
          content: (
            <LazyToolSection>
              <LazyAssetActivitySection
                assetKind={assetKind}
                assetId={assetId}
              />
            </LazyToolSection>
          ),
        }
      : null,
  ];
  const toolItems = rawToolItems.filter(
    (item): item is AssetToolItem => item !== null,
  );

  return (
    <div className="grid min-w-0 gap-2 xl:col-span-2">
      {headerToolsTarget && toolItems.length > 0
        ? createPortal(
            <AssetToolsOverlay
              items={toolItems}
              citationCount={citationsState.citations?.length ?? 0}
              activityCount={activityCount}
            />,
            headerToolsTarget,
          )
        : null}
      {has("lineage") ? (
        <div className="min-w-0">
          <Suspense fallback={<AssetInfoToolSkeleton rows={5} />}>
            <LazyAssetLineageSection
              projectId={projectId}
              assetKind={assetKind}
              assetId={assetId}
              compact={compactLineage}
            />
          </Suspense>
        </div>
      ) : null}
    </div>
  );
}

function LazyToolSection({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={<AssetInfoToolSkeleton compact rows={4} />}>
      {children}
    </Suspense>
  );
}

interface AssetToolItem extends AssetInfoTab {
  tone: "blue" | "violet" | "neutral";
  emptyActionLabel?: string;
}

function AssetToolsOverlay({
  items,
  citationCount,
  activityCount,
}: {
  items: AssetToolItem[];
  citationCount: number;
  activityCount: number | null;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  return (
    <div className="relative z-30">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs font-medium shadow-sm hover:bg-surface-hover"
        aria-expanded={open}
      >
        {i18nT("Asset tools")}
        <ToolStatusTags
          citationCount={citationCount}
          activityCount={activityCount}
          compact
        />
        <ShellChevronDownIcon className="h-3.5 w-3.5 text-muted-foreground" />
      </button>
      {open ? (
        <div className="absolute right-0 top-full mt-1 w-[min(24rem,calc(100vw-2rem))] overflow-hidden rounded-lg border border-border bg-background shadow-xl">
          <div className="border-b border-border px-3 py-2">
            <div className="text-sm font-semibold">{i18nT("Asset tools")}</div>
          </div>
          <AssetToolsAccordion items={items} />
        </div>
      ) : null}
    </div>
  );
}

function AssetToolsAccordion({ items }: { items: AssetToolItem[] }) {
  const [activeId, setActiveId] = useState<string | null>(null);
  return (
    <div className="max-h-[min(34rem,calc(100vh-6rem))] overflow-y-auto">
      {items.map((item) => (
        <div key={item.id} className="border-b border-border last:border-b-0">
          <button
            type="button"
            onClick={() =>
              setActiveId((current) => (current === item.id ? null : item.id))
            }
            className="flex h-9 w-full items-center justify-between gap-3 px-3 text-left text-xs font-medium hover:bg-surface-hover"
            aria-expanded={activeId === item.id}
          >
            <span>{item.label}</span>
            <ToolRowBadge item={item} />
          </button>
          {activeId === item.id ? (
            <div className="max-h-[22rem] overflow-auto border-t border-border bg-muted/10 p-2.5 [&_section]:border-t-0 [&_section]:pt-0 [&_section_header]:mb-1 [&_h2]:text-xs">
              {item.content}
            </div>
          ) : null}
        </div>
      ))}
    </div>
  );
}

function ToolRowBadge({ item }: { item: AssetToolItem }) {
  const { t: i18nT } = useI18n();
  if (item.emptyActionLabel) {
    return (
      <span className="rounded-full border border-border bg-muted/30 px-1.5 py-px text-caption font-medium text-muted-foreground">
        {item.emptyActionLabel}
      </span>
    );
  }
  if (typeof item.count === "number") {
    const active = item.count > 0;
    return (
      <span
        className={`rounded-full border px-1.5 py-px text-caption font-medium ${
          active && item.tone === "blue"
            ? "border-sky-500/25 bg-sky-500/10 text-sky-800"
            : active && item.tone === "violet"
              ? "border-violet-500/25 bg-violet-500/10 text-violet-800"
              : "border-border bg-muted/30 text-muted-foreground"
        }`}
      >
        {item.count.toLocaleString(getActiveLocale())}
      </span>
    );
  }
  return (
    <span className="text-caption text-muted-foreground">{i18nT("Open")}</span>
  );
}

function SetupToolPanel({
  title,
  body,
  href,
  actionLabel,
}: {
  title: string;
  body: string;
  href: string;
  actionLabel: string;
}) {
  return (
    <div className="grid gap-2 text-xs">
      <div>
        <div className="font-medium text-foreground">{title}</div>
        <div className="mt-0.5 text-muted-foreground">{body}</div>
      </div>
      <Link
        to={href}
        className="inline-flex h-7 w-fit items-center rounded-md border border-border bg-background px-2 text-xs font-medium hover:bg-surface-hover"
      >
        {actionLabel}
      </Link>
    </div>
  );
}

function ToolStatusTags({
  citationCount,
  activityCount,
  compact = false,
}: {
  citationCount: number;
  activityCount: number | null;
  compact?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const tags: Array<{ label: string; tone: string }> = [];
  if (citationCount > 0) {
    tags.push({
      label: i18nT("{count, plural, one {# citation} other {# citations}}", {
        count: citationCount,
      }),
      tone: "border-sky-500/25 bg-sky-500/10 text-sky-800",
    });
  }
  if (activityCount && activityCount > 0) {
    tags.push({
      label: i18nT("activity"),
      tone: "border-violet-500/25 bg-violet-500/10 text-violet-800",
    });
  }
  if (tags.length === 0) {
    return compact ? null : (
      <span className="text-xs font-normal text-muted-foreground">
        {i18nT("Notes, citations, quality, glossary, and activity")}
      </span>
    );
  }
  return (
    <span className="flex flex-wrap gap-1">
      {tags.map((tag) => (
        <span
          key={tag.label}
          className={`rounded-full border px-1.5 py-px text-caption font-medium ${tag.tone}`}
        >
          {tag.label}
        </span>
      ))}
    </span>
  );
}
