import type { ComponentProps } from "react";
import { createPortal } from "react-dom";
import { GraphSearchOverlay } from "./GraphSearchOverlay";

type Props = Omit<ComponentProps<typeof GraphSearchOverlay>, "inline"> & {
  visible: boolean;
  headerSlot: HTMLElement | null;
};

/** Search remains usable while a canvas is loading or its current view is empty. */
export function CompactPaneSearch({ visible, headerSlot, ...props }: Props) {
  if (!visible) return null;
  const overlay = (
    <GraphSearchOverlay
      key={props.pathSource ? `path-${props.pathSource.id}` : "find"}
      {...props}
      inline={headerSlot !== null}
    />
  );
  return headerSlot ? createPortal(overlay, headerSlot) : overlay;
}
