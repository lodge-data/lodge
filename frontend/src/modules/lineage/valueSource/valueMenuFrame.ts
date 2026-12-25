import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type RefObject,
} from "react";

const EDGE_GAP = 8;

/** The tallest a value menu grows, as a share of the viewport. */
const MAX_HEIGHT_SHARE = 0.7;

/**
 * Where a value menu opened at viewport point (x, y) sits. It opens below the
 * point, or above it when there is more room there, and keeps that side: as
 * its panels load and grow it extends away from the point and then scrolls
 * inside, so the row or button under the pointer never jumps to the other
 * side of the point. Horizontally it stays inside the viewport.
 */
export function useMenuPlacement(
  menuRef: RefObject<HTMLElement | null>,
  x: number,
  y: number,
): CSSProperties {
  const [left, setLeft] = useState(x);
  const vertical = useMemo(() => {
    const viewport = window.innerHeight;
    const below = viewport - y - EDGE_GAP;
    const above = y - EDGE_GAP;
    const tallest = viewport * MAX_HEIGHT_SHARE;
    const down = below >= tallest || below >= above;
    const maxHeight = Math.max(0, Math.min(tallest, down ? below : above));
    return down ? { top: y, maxHeight } : { bottom: viewport - y, maxHeight };
  }, [y]);
  useLayoutEffect(() => {
    const menu = menuRef.current;
    if (!menu) return;
    const place = () => {
      const width = menu.getBoundingClientRect().width;
      const next = Math.max(EDGE_GAP, Math.min(x, window.innerWidth - width - EDGE_GAP));
      setLeft((current) => (current === next ? current : next));
    };
    place();
    const observer = new ResizeObserver(place);
    observer.observe(menu);
    return () => observer.disconnect();
  }, [menuRef, x]);
  return { left, ...vertical };
}

/** Closes a value menu on Escape and on a window resize, while ``active``. */
export function useMenuDismiss(onClose: () => void, active = true) {
  useEffect(() => {
    if (!active) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", escape);
    window.addEventListener("resize", onClose);
    return () => {
      document.removeEventListener("keydown", escape);
      window.removeEventListener("resize", onClose);
    };
  }, [onClose, active]);
}

const MOVES = new Set(["ArrowDown", "ArrowUp", "Home", "End"]);

/**
 * Arrow keys walk a value menu's items (Home and End jump to its ends).
 * Items are the elements marked ``data-menu-item`` that are enabled and not
 * in a hidden panel (a menu keeps panels mounted under a ``hidden`` class); a select keeps its own arrow keys, a search box hands them over.
 */
export function moveMenuFocus(event: ReactKeyboardEvent<HTMLElement>) {
  if (!MOVES.has(event.key) || event.target instanceof HTMLSelectElement) return;
  if (event.target instanceof HTMLInputElement && (event.key === "Home" || event.key === "End")) return;
  const items = [...event.currentTarget.querySelectorAll<HTMLElement>("[data-menu-item]")].filter(
    (item) => !item.closest("[inert]") && !(item as HTMLButtonElement).disabled,
  );
  if (items.length === 0) return;
  const index = items.indexOf(document.activeElement as HTMLElement);
  const last = items.length - 1;
  const next =
    event.key === "Home"
      ? 0
      : event.key === "End"
        ? last
        : event.key === "ArrowDown"
          ? index < 0 || index === last ? 0 : index + 1
          : index <= 0 ? last : index - 1;
  event.preventDefault();
  items[next]?.focus();
}
