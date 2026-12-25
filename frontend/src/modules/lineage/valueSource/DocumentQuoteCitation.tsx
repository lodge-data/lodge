import { IconCircleCheck } from "@tabler/icons-react";
import { Link } from "react-router-dom";

import { useI18n } from "@/lib/i18n";
import type { PropertyDocumentCitation } from "@/modules/network-analysis/types";

/** The document page and exact quote a value was asserted from. A reader who
 *  may not read the document sees that a page backs the value, without its
 *  words or title. Built from spans so it can sit inside a link row; pass no
 *  `href` there, as the row already opens the page. */
export function DocumentQuoteCitation({
  citation,
  href,
}: {
  citation: PropertyDocumentCitation;
  href: string | null;
}) {
  const { t } = useI18n();
  const heading = citationHeading(citation, t);
  const verified = citation.verification?.status === "verified";
  return (
    <span className="mt-1.5 block space-y-1" data-testid="document-quote-citation">
      {href && !citation.quote_withheld ? (
        <Link
          to={href}
          className="text-primary block font-medium underline-offset-2 hover:underline"
          title={t("Open this page of the document")}
        >
          {heading}
        </Link>
      ) : (
        <span className="block font-medium">{heading}</span>
      )}
      {citation.quote !== null ? (
        <span className="border-border text-foreground block whitespace-pre-wrap break-words border-l-2 pl-2 leading-5">
          {t("“{value0}”", { value0: citation.quote })}
        </span>
      ) : null}
      {citation.quote_withheld && (
        <span className="text-muted-foreground text-caption block">
          {t("The quote is hidden because you cannot read this document.")}
        </span>
      )}
      {!citation.quote_withheld && verified && (
        <span className="text-caption flex items-center gap-1 text-emerald-700 dark:text-emerald-400">
          <IconCircleCheck size={14} aria-hidden className="shrink-0" />
          {t("Quote verified on this page")}
        </span>
      )}
    </span>
  );
}

/** "From page 14 of Permit", or as much of it as the reader may see. */
function citationHeading(
  citation: PropertyDocumentCitation,
  t: ReturnType<typeof useI18n>["t"],
): string {
  const page = citation.page_number;
  const title = citation.document_title;
  if (title && page !== null)
    return t("From page {value0} of {value1}", { value0: page, value1: title });
  if (title) return t("From {value0}", { value0: title });
  if (page !== null)
    return t("From page {value0} of a document", { value0: page });
  return t("From a document");
}
