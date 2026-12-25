import type { ReactNode } from "react";

import type { ConnectorTypeSpec } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { lostLabel } from "./reducedAccess";

/** The warning shown before moving a source to a login that can do less. */
export function ReducedAccessNotice({
  lost,
  spec,
  children,
}: {
  lost: string[];
  spec: ConnectorTypeSpec | undefined;
  /** Actions shown under the list, such as "Use it anyway". */
  children?: ReactNode;
}) {
  return (
    <div
      role="alert"
      className="space-y-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm"
    >
      <p className="font-medium">{defineSourceText("This login can do less:")}</p>
      <ul className="list-disc pl-5">
        {lost.map((item) => (
          <li key={item}>{lostLabel(item, spec)}</li>
        ))}
      </ul>
      {children}
    </div>
  );
}
