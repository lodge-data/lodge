import { HistoryMenu } from "@/modules/lineage/valueHistory/HistoryMenu";
import { publicHistoryReader } from "./publicValueHistory";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { moveMenuFocus, useMenuDismiss, useMenuPlacement } from "@/modules/lineage/valueSource/valueMenuFrame";
import { ValueBreakdownView } from "@/modules/lineage/valueSource/ValueBreakdownView";
import type { ValueMenuRequest, ValueRef } from "@/modules/lineage/valueSource/valueMenuRequest";
import type { PublicAppTransport } from "./publicAppBridge";
import { PublicValueSourceDetail } from "./PublicValueSourceDetail";
import { publicBreakdownReader } from "./publicValueSource";

/**
 * The value menu of a published app's host page. It reads with the viewer's
 * own app credential (a guest's or a member's), never a Lodge session, so a
 * viewer sees each source, row and upstream step only as far as their access
 * allows. It links nowhere in Lodge: a viewer of the app may have no Lodge
 * account. `request.x/y` are viewport coordinates of this document.
 */
export function PublicValueSourceMenu({
  request,
  transport,
  onClose,
}: {
  request: ValueMenuRequest;
  transport: PublicAppTransport;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const ref = useRef<HTMLDivElement>(null);
  const placement = useMenuPlacement(ref, request.x, request.y);
  const derived = request.derived || request.refs.length > 1;
  const [selected, setSelected] = useState<ValueRef | null>(derived ? null : (request.refs[0] ?? null));
  const historyReader = useMemo(() => publicHistoryReader(transport), [transport]);
  const read = useMemo(() => publicBreakdownReader(transport), [transport]);
  // The breakdown table replaces the menu on screen; the menu stays mounted
  // under it, so closing the table returns to the same drill level.
  const [covered, setCovered] = useState(false);
  useMenuDismiss(onClose, !covered);

  // Focus moves out of the app frame to the menu itself, so Escape reaches
  // this document and Tab walks the menu from its top; no row or button is
  // picked for the viewer.
  useEffect(() => {
    if (!covered) ref.current?.focus({ preventScroll: true });
  }, [selected, covered]);

  return createPortal(
    <>
      {/* Catches the dismissing click anywhere, over the app frame too. */}
      {covered ? null : (
        <div
          aria-hidden
          className="fixed inset-0 z-[80]"
          onMouseDown={onClose}
          onContextMenu={(event) => {
            event.preventDefault();
            onClose();
          }}
        />
      )}
      <div
        ref={ref}
        role="dialog"
        tabIndex={-1}
        aria-label={i18nT("Where this value came from")}
        className={cn(
          "fixed z-[81] flex max-w-[calc(100vw-16px)] flex-col overflow-hidden rounded border border-border bg-popover text-popover-foreground shadow-lg outline-none",
          derived ? "w-96" : "w-80",
          covered && "hidden",
        )}
        style={placement}
        onKeyDown={moveMenuFocus}
      >
        <HistoryMenu reader={historyReader} request={request} selected={selected}>
          {selected ? (
            <PublicValueSourceDetail
              key={`${selected.entityId ?? selected.relationshipId}:${selected.property ?? ""}`}
              transport={transport}
              valueRef={selected}
              onBack={derived ? () => setSelected(null) : null}
            />
          ) : null}
          {derived ? (
            // Kept mounted under a selected input, so Back returns to the same
            // drill level without reading it again. A viewer of the app may
            // have no Lodge account, so a failure never offers Lodge's sign-in.
            <div className={selected ? "hidden" : "flex min-h-0 flex-col"} inert={selected !== null}>
              <ValueBreakdownView
                request={request}
                read={read}
                onSelect={setSelected}
                onTableOpenChange={setCovered}
                signInHref={null}
              />
            </div>
          ) : null}
        </HistoryMenu>
      </div>
    </>,
    document.body,
  );
}
