import { useMemo, useRef, useState, type ReactNode } from "react";
import { useI18n } from "@/lib/i18n";
import type { ValueMenuRequest, ValueRef } from "../valueSource/valueMenuRequest";
import { ValueHistoryPanel, type HistoryTarget } from "./ValueHistoryPanel";
import type { HistoryReader } from "./valueHistoryApi";

/** Preserve the current drill path and source panel while inspecting history. */
export function HistoryMenu({
  reader, request, selected, children,
}: {
  reader: HistoryReader;
  request: ValueMenuRequest;
  selected: ValueRef | null;
  children: ReactNode;
}) {
  const { t } = useI18n();
  const [target, setTarget] = useState<HistoryTarget | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const ids = useMemo(() => {
    if (request.refs.some((ref) => !ref.entityId)) return [];
    return [...new Set(request.refs.flatMap((ref) => ref.entityId ? [ref.entityId] : []))];
  }, [request.refs]);

  return (
    <>
      {target ? (
        <div ref={panel} className="flex min-h-0 flex-col">
          <ValueHistoryPanel
            reader={reader}
            target={target}
            title={selected ? (selected.property ?? t("Value")) : (request.label ?? t("Computed value"))}
            onBack={() => {
              setTarget(null);
              requestAnimationFrame(() => button.current?.focus());
            }}
          />
        </div>
      ) : null}
      <div className={target ? "hidden" : "flex min-h-0 flex-col"} inert={target !== null}>
        {children}
        {selected || ids.length ? (
          <button
            ref={button}
            type="button"
            data-menu-item
            className="shrink-0 border-t border-border px-3 py-2 text-left text-xs hover:bg-surface-hover focus-visible:bg-surface-hover"
            onClick={() => {
              setTarget(selected ? { kind: "value", ref: selected } : { kind: "records", entityIds: ids });
              requestAnimationFrame(() => panel.current?.querySelector("button")?.focus());
            }}
          >
            {selected ? t("History") : t("History of these records")}
          </button>
        ) : null}
      </div>
    </>
  );
}
