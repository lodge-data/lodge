import { useLayoutEffect, type RefObject } from "react";

/** Hidden panes cannot measure wrapping; remeasure when their width returns. */
export function useComposerHeight(
  ref: RefObject<HTMLTextAreaElement | null>,
  input: string,
) {
  useLayoutEffect(() => {
    const textarea = ref.current;
    if (!textarea) return;
    let width = -1;
    let frame: number | null = null;
    const resize = () => {
      const nextWidth = textarea.getBoundingClientRect().width;
      width = nextWidth;
      if (!input) {
        textarea.style.height = "40px";
      } else if (nextWidth > 0) {
        textarea.style.height = "0px";
        const border = textarea.offsetHeight - textarea.clientHeight;
        textarea.style.height = `${Math.max(40, Math.min(textarea.scrollHeight + border, 160))}px`;
      }
    };
    resize();
    const observer = new ResizeObserver(() => {
      if (textarea.getBoundingClientRect().width === width || frame !== null)
        return;
      frame = requestAnimationFrame(() => {
        frame = null;
        resize();
      });
    });
    observer.observe(textarea);
    return () => {
      observer.disconnect();
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, [ref, input]);
}
