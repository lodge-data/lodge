import { createContext, useContext, useState, useEffect } from "react";

/** Portalled controls follow their owning pane without unmounting its editor. */
export const SurfaceActivityContext = createContext(true);
export function useSurfaceActive() {
  return useContext(SurfaceActivityContext);
}
export function useSurfaceOpen<
  T extends {
    open?: boolean;
    defaultOpen?: boolean;
    onOpenChange?: (open: boolean) => void;
  },
>(props: T) {
  const active = useSurfaceActive();
  const [uncontrolledOpen, setUncontrolledOpen] = useState(
    props.defaultOpen ?? false,
  );
  useEffect(() => {
    if (!active) setUncontrolledOpen(false);
  }, [active]);
  return {
    ...props,
    open: active && (props.open ?? uncontrolledOpen),
    onOpenChange: (open: boolean) => {
      setUncontrolledOpen(open);
      props.onOpenChange?.(open);
    },
  };
}
