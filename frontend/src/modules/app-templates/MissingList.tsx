import { useI18n } from "@/lib/i18n";

import { plainMissing } from "./installReport";

/** The bordered row list the install and update views share. */
export const ROW_LIST =
  "divide-y divide-border rounded-lg border border-border";

/** What a definition still needs before it fits, one line each, in words. */
export function MissingList({ missing }: { missing: string[] }) {
  const { t: i18nT } = useI18n();
  if (missing.length === 0) return null;
  return (
    <ul className="text-label text-muted-foreground">
      {missing.map((item) => (
        <li key={item} className="break-words">
          {i18nT("Missing {value0}", { value0: plainMissing(item) })}
        </li>
      ))}
    </ul>
  );
}
