import { IconArrowUpRight, IconCircleCheck } from "@tabler/icons-react";

import { useI18n } from "@/lib/i18n";
import { readableDetails, receiptHref, type ActionReceipt } from "./actionReceipts";

/** One line for one change the AI made: what it did, to what, and the way there. */
export function ActionReceiptCard({
  receipt,
  projectId,
}: {
  receipt: ActionReceipt;
  projectId: string | null;
}) {
  const { t } = useI18n();
  const href = projectId ? receiptHref(receipt.target, projectId) : null;
  const details = readableDetails(receipt);
  return (
    <div className="mt-2 flex min-w-0 items-center gap-2 text-xs">
      <IconCircleCheck
        className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400"
        aria-hidden
      />
      <span className="min-w-0 flex-1 truncate">
        <span className="font-medium">{receipt.title}</span>
        {details.length > 0 ? (
          <span className="text-muted-foreground">
            {" · "}
            {details.map((detail) => detail.value).join(" · ")}
          </span>
        ) : null}
      </span>
      {href ? (
        <a
          href={href}
          className="flex shrink-0 items-center gap-1 font-medium text-primary hover:underline"
        >
          {t("Open")}
          <IconArrowUpRight className="h-3.5 w-3.5" aria-hidden />
        </a>
      ) : null}
    </div>
  );
}
