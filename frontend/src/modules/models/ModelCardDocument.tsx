import { IconDownload } from "@tabler/icons-react";
import type { ReactNode } from "react";

import { MarkdownText } from "@/components/shared/MarkdownText";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";
import type { ModelCard } from "./api";
import { downloadModelCard, modelCardBody } from "./modelCardPresentation";

export function ModelCardDocument({
  card,
  actions,
  className = "",
}: {
  card: ModelCard;
  actions?: ReactNode;
  className?: string;
}) {
  const { t: i18nT } = useI18n();
  const metadata = Object.entries(card.hf_metadata).filter(
    ([key]) => key !== "tags" && key !== "metrics",
  );
  const tags = Array.isArray(card.hf_metadata.tags)
    ? card.hf_metadata.tags.filter(
        (value): value is string => typeof value === "string",
      )
    : [];

  return (
    <article
      className={`flex min-h-0 flex-col ${className}`}
      data-testid="hf-model-card"
    >
      <div className="flex min-h-9 min-w-0 shrink-0 items-center gap-2 border-b px-3 py-1.5">
        <span className="shrink-0 text-xs font-semibold">
          {i18nT("README.md")}
        </span>
        <span className="min-w-0 truncate text-caption text-muted-foreground max-sm:hidden">
          {i18nT("Hugging Face model card")}
        </span>
        <div className="ml-auto flex min-w-0 shrink-0 items-center gap-1">
          {actions}
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                size="icon-sm"
                variant="ghost"
                onClick={() => downloadModelCard(card.readme_markdown)}
                aria-label={i18nT("Download model card")}
              >
                <IconDownload className="h-3.5 w-3.5" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>{i18nT("Download README.md")}</TooltipContent>
          </Tooltip>
        </div>
      </div>
      <div className="shrink-0 border-b px-3 py-2 text-caption">
        <dl className="flex flex-wrap gap-x-5 gap-y-1">
          {metadata.map(([key, value]) => (
            <div key={key} className="flex min-w-0 gap-1.5">
              <dt className="text-muted-foreground">
                {key.replaceAll("_", " ")}
              </dt>
              <dd className="max-w-64 truncate font-mono">{String(value)}</dd>
            </div>
          ))}
        </dl>
        {tags.length ? (
          <div className="mt-1.5 flex min-w-0 gap-1 overflow-x-auto">
            {tags.map((tag) => (
              <span
                key={tag}
                className="shrink-0 border bg-muted/30 px-1.5 py-0.5"
              >
                {tag}
              </span>
            ))}
          </div>
        ) : null}
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-5 py-4">
        <div className="prose prose-sm max-w-4xl dark:prose-invert prose-headings:scroll-mt-4 prose-table:text-xs">
          <MarkdownText>{modelCardBody(card.readme_markdown)}</MarkdownText>
        </div>
      </div>
    </article>
  );
}
