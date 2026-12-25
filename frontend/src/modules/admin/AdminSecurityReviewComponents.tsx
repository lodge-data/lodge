/* eslint-disable react-refresh/only-export-components */
import {
  IconAlertTriangle,
  IconArrowRight,
  IconBroadcast,
  IconKey,
  IconLink,
  IconRobot,
  IconSend,
  IconShieldCheck,
  IconWebhook,
} from "@tabler/icons-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { formatTimestamp } from "@/lib/formatTimestamp";
import { AdminMetricTile } from "./adminUxControls";
import {
  useI18n,
  defineSourceText,
  defineText,
  sourceText,
  getActiveLocale,
} from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

export interface CategoryItem {
  id: string;
  [key: string]: unknown;
}

export interface Category {
  label: LocalizedText;
  active_count: number;
  items: CategoryItem[];
  truncated: boolean;
}

export interface SecurityReview {
  tenant_id: string | null;
  collected_at: string;
  total_active: number;
  categories: Category[];
}

export type ReviewView =
  "needs_review" | "credentials" | "external" | "outbound" | "all";

const CATEGORY_META: Record<
  string,
  {
    title: LocalizedText;
    icon: typeof IconKey;
    description: LocalizedText;
    href: string;
    actionLabel: LocalizedText;
    group: Exclude<ReviewView, "needs_review" | "all">;
    review: (item: CategoryItem) => string | null;
  }
> = {
  service_accounts: {
    title: defineText("Service accounts"),
    icon: IconRobot,
    description: defineText(
      "Programmatic identities that can act without a human session.",
    ),
    href: "/admin/users",
    actionLabel: defineText("Open Users"),
    group: "credentials",
    review: () =>
      defineSourceText(
        "Confirm every active service account still has an owner.",
      ),
  },
  api_keys: {
    title: defineText("API keys"),
    icon: IconKey,
    description: defineText("Active personal and service-account keys."),
    href: "/admin/api-keys",
    actionLabel: defineText("Open API Keys"),
    group: "credentials",
    review: (item) =>
      item.expires_at
        ? null
        : defineSourceText("API key has no expiration date."),
  },
  webhook_subscriptions: {
    title: defineText("Webhooks"),
    icon: IconWebhook,
    description: defineText(
      "Outbound receivers for product and domain events.",
    ),
    href: "/admin/webhooks",
    actionLabel: defineText("Open Webhooks"),
    group: "outbound",
    review: () =>
      defineSourceText("Confirm the receiver is still trusted and necessary."),
  },
  share_links: {
    title: defineText("Share links"),
    icon: IconLink,
    description: defineText(
      "Capability URLs granting recipient access to assets.",
    ),
    href: "/admin/embeds",
    actionLabel: defineText("Open Embeds"),
    group: "external",
    review: (item) => {
      if (!item.expires_at)
        return defineSourceText("Share link has no expiration date.");
      if (!item.has_password)
        return defineSourceText("Share link has no password.");
      return null;
    },
  },
  embed_tokens: {
    title: defineText("Embed tokens"),
    icon: IconBroadcast,
    description: defineText(
      "Public iframe tokens for published embedded assets.",
    ),
    href: "/admin/embeds",
    actionLabel: defineText("Open Embeds"),
    group: "external",
    review: (item) =>
      item.expires_at
        ? null
        : defineSourceText("Embed token has no expiration date."),
  },
  audit_destinations: {
    title: defineText("Audit streaming destinations"),
    icon: IconSend,
    description: defineText(
      "External SIEMs and webhooks receiving audit events.",
    ),
    href: "/admin/audit-destinations",
    actionLabel: defineText("Open Audit Streaming"),
    group: "outbound",
    review: () =>
      defineSourceText(
        "Confirm the receiver still belongs in the audit stream.",
      ),
  },
};

export function categoryMeta(category: Category) {
  return (
    CATEGORY_META[sourceText(category.label)] ?? {
      title: category.label,
      icon: IconShieldCheck,
      description: defineText("Active capability surface."),
      href: "/admin/security-review",
      actionLabel: defineText("Review"),
      group: "external" as const,
      review: () => defineSourceText("Review this active surface."),
    }
  );
}

export function reviewReasons(category: Category) {
  const meta = categoryMeta(category);
  return category.items
    .map((item) => meta.review(item))
    .filter((reason): reason is string => Boolean(reason));
}

export function categoryNeedsReview(category: Category) {
  if (category.active_count === 0) return false;
  return reviewReasons(category).length > 0 || category.truncated;
}

export function scopedCategories(categories: Category[], view: ReviewView) {
  return categories.filter((category) => {
    if (view === "needs_review") return categoryNeedsReview(category);
    if (view === "all") return true;
    return categoryMeta(category).group === view;
  });
}

export function exposureAnswer(data: SecurityReview) {
  const reviewCount = data.categories.filter(categoryNeedsReview).length;
  if (reviewCount > 0) {
    return defineSourceText(
      "{count, plural, one {# exposure surface needs review} other {# exposure surfaces need review}}",
      { count: reviewCount },
    );
  }
  if (data.total_active === 0) return "No active exposure surfaces found";
  return "Active exposure surfaces are inventoried";
}

export function ViewButton({
  view,
  active,
  count,
  onClick,
  children,
}: {
  view: ReviewView;
  active: ReviewView;
  count: number;
  onClick: (view: ReviewView) => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={() => onClick(view)}
      className={`rounded border px-3 py-1.5 text-xs ${
        active === view
          ? "selection-glass font-medium text-foreground"
          : "border-border text-muted-foreground hover:bg-surface-hover hover:text-foreground"
      }`}
    >
      {children}
      <span className="ml-1 rounded bg-muted px-1 text-caption">{count}</span>
    </button>
  );
}

export function SummaryTile({
  label,
  value,
}: {
  label: LocalizedText;
  value: number;
  tone?: "warn";
}) {
  const { t: i18nT } = useI18n();
  return <AdminMetricTile label={i18nT(label)} value={value} />;
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "None";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString(getActiveLocale());
  if (typeof value === "string") {
    if (/^\d{4}-\d{2}-\d{2}T/.test(value)) return formatTimestamp(value);
    return value;
  }
  return "Available in JSON export";
}

function itemLabel(item: CategoryItem) {
  const name = item.name;
  if (typeof name === "string" && name.trim()) return name;
  const assetKind = item.asset_kind;
  if (typeof assetKind === "string") return assetKind;
  return String(item.id).slice(0, 8);
}

function SampleRows({ category }: { category: Category }) {
  const { t: i18nT } = useI18n();
  const rows = category.items.slice(0, 5);
  if (rows.length === 0) {
    return (
      <div className="text-xs text-muted-foreground">
        {i18nT("No active rows.")}
      </div>
    );
  }
  const keys = Array.from(
    new Set(rows.flatMap((item) => Object.keys(item))),
  ).filter((key) => key !== "id" && key !== "tenant_id");
  return (
    <div className="grid gap-1">
      {rows.map((item) => (
        <div
          key={String(item.id)}
          className="rounded border border-border bg-muted/20 px-2 py-1.5 text-xs"
        >
          <div className="font-medium text-foreground">{itemLabel(item)}</div>
          <div className="mt-0.5 flex flex-wrap gap-x-3 gap-y-1 text-muted-foreground">
            {keys.slice(0, 4).map((key) => (
              <span key={key}>
                {key.replace(/_/g, " ")}: {formatCell(item[key])}
              </span>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

export function ExposureCard({ category }: { category: Category }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { canOpen } = useAdminCan();
  const [expanded, setExpanded] = useState(false);
  const meta = categoryMeta(category);
  const Icon = meta.icon;
  const reasons = reviewReasons(category);
  const needsReview = categoryNeedsReview(category);
  const uniqueReasons = Array.from(new Set(reasons)).slice(0, 3);
  return (
    <article className="rounded border border-border bg-card p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Icon className="h-4 w-4 text-muted-foreground" />
            <h2 className="text-sm font-semibold text-foreground">
              {i18nT(meta.title)}
            </h2>
            <span className="rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
              {i18nRich("{value0} active", { value0: category.active_count })}
            </span>
            {needsReview ? (
              <span className="inline-flex items-center gap-1 rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-xs text-amber-700">
                <IconAlertTriangle className="h-3 w-3" />
                {i18nRich("Needs review")}
              </span>
            ) : null}
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {i18nT(meta.description)}
          </p>
        </div>
        {canOpen(meta.href) && (
          <Button
            asChild
            size="sm"
            variant={needsReview ? "default" : "outline"}
          >
            <Link to={meta.href}>
              {i18nT(meta.actionLabel)}
              <IconArrowRight className="ml-1 h-3.5 w-3.5" />
            </Link>
          </Button>
        )}
      </div>
      {uniqueReasons.length > 0 || category.truncated ? (
        <div className="mt-3 rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800">
          {category.truncated ? (
            <div>
              {i18nT(
                "Showing recent rows only; review the owning page for the full list.",
              )}
            </div>
          ) : null}
          {uniqueReasons.map((reason) => (
            <div key={reason}>{reason}</div>
          ))}
        </div>
      ) : null}
      <div className="mt-3">
        <SampleRows category={category} />
      </div>
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        className="mt-3 rounded border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-surface-hover hover:text-foreground"
      >
        {expanded
          ? i18nT("Hide technical details")
          : i18nT("Show technical details")}
      </button>
      {expanded ? (
        <pre className="mt-2 max-h-64 overflow-auto rounded border border-border bg-muted/20 p-2 text-caption text-muted-foreground">
          {JSON.stringify(category.items, null, 2)}
        </pre>
      ) : null}
    </article>
  );
}
