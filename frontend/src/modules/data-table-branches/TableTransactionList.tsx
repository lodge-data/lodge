import { IconGitCommit } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useI18n, getActiveLocale } from "@/lib/i18n";
import type { DataTableTransactionRead } from "./api";

export function TableTransactionList({
  transactions,
  transactionId,
  busyKey,
  onPin,
}: {
  transactions: DataTableTransactionRead[];
  transactionId: string | null;
  busyKey: string | null;
  onPin: (id: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const shortId = (id: string) => id.slice(0, 8);
  const formatTime = (value: string) =>
    new Intl.DateTimeFormat(getActiveLocale(), {
      dateStyle: "short",
      timeStyle: "short",
    }).format(new Date(value));
  return (
    <ul className="space-y-1">
      {transactions.length === 0 ? (
        <li className="text-xs text-muted-foreground">
          {i18nT("No commits yet.")}
        </li>
      ) : null}
      {transactions.map((t) => {
        const isPinned = transactionId === t.id;
        return (
          <li
            key={t.id}
            className="flex items-center gap-2 rounded px-2 py-1 text-xs hover:bg-surface-hover"
            data-testid={`transaction-row-${t.id}`}
          >
            <IconGitCommit className="h-3 w-3 text-muted-foreground" />
            {i18nRich(
              "<tag0>{value0}</tag0> <tag1> {value1} </tag1> <tag2> {value2} </tag2> <tag3> {value3} </tag3>",
              {
                value0: shortId(t.id),
                tag0: (chunks) => (
                  <span className="font-mono text-caption">{chunks}</span>
                ),
                value1: t.transaction_type,
                tag1: (chunks) => (
                  <span className="text-muted-foreground">{chunks}</span>
                ),
                value2:
                  t.row_count === null
                    ? i18nT("Not counted")
                    : i18nT("{count} rows", {
                        count: t.row_count.toLocaleString(getActiveLocale()),
                      }),
                tag2: (chunks) => (
                  <span className="text-muted-foreground">{chunks}</span>
                ),
                value3: formatTime(t.committed_at),
                tag3: (chunks) => (
                  <span className="ml-auto text-muted-foreground">
                    {chunks}
                  </span>
                ),
              },
            )}
            {!isPinned ? (
              <Button
                variant="ghost"
                size="xs"
                onClick={() => onPin(t.id)}
                disabled={busyKey === `pin:${t.id}`}
                data-testid={`transaction-pin-${t.id}`}
                title={i18nT("View this commit")}
              >
                {i18nT("Pin")}
              </Button>
            ) : (
              <span className="text-amber-700 dark:text-amber-400">
                {i18nT("pinned")}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
