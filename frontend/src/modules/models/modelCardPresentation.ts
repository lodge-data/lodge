import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import type { ModelCardReviewStatus } from "./api";

export const MODEL_CARD_REVIEW_STATUS_LABELS: Record<ModelCardReviewStatus, LocalizedText> = {
  draft: defineText("Draft"),
  in_review: defineText("In review"),
  approved: defineText("Approved"),
};

export function modelCardBody(readme: string): string {
  if (!readme.startsWith("---\n")) return readme;
  const closing = readme.indexOf("\n---\n", 4);
  return closing === -1 ? readme : readme.slice(closing + 5).trimStart();
}

export function downloadModelCard(readme: string, filename = "README.md") {
  const url = URL.createObjectURL(
    new Blob([readme], { type: "text/markdown;charset=utf-8" }),
  );
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}
