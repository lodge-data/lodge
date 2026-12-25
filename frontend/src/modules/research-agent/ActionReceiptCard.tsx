import { IconArrowUpRight, IconCircleCheck } from "@tabler/icons-react";
import { receiptHref, type ActionReceipt } from "./actionReceipts";

export function ActionReceiptCard({
  receipt,
  projectId,
}: {
  receipt: ActionReceipt;
  projectId: string | null;
}) {
  const href = projectId ? receiptHref(receipt.target, projectId) : null;
  return (
    <div className="mt-2 border border-border bg-background text-xs">
      <div className="flex min-w-0 items-center gap-2 border-b border-border px-3 py-2">
        <IconCircleCheck className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden />
        <span className="min-w-0 flex-1 truncate font-medium">{receipt.title}</span>
        <span className="shrink-0 text-caption font-medium uppercase tracking-wide text-emerald-600 dark:text-emerald-400">{receipt.status}</span>
      </div>
      {receipt.details.length > 0 ? (
        <dl className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-3 gap-y-1 px-3 py-2 text-caption">
          {receipt.details.map((detail, index) => (
            <div key={`${detail.label}-${index}`} className="contents">
              <dt className="truncate text-muted-foreground">{detail.label}</dt>
              <dd className="min-w-0 break-words text-foreground">{detail.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {href ? (
        <a href={href} className="flex items-center justify-end gap-1 border-t border-border px-3 py-2 font-medium text-primary hover:bg-surface-hover">
          Open in workbench
          <IconArrowUpRight className="h-3.5 w-3.5" aria-hidden />
        </a>
      ) : null}
    </div>
  );
}
