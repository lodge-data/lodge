import {
  Children,
  cloneElement,
  useEffect,
  useMemo,
  useState,
  type HTMLAttributes,
  type ReactElement,
  type ReactNode,
} from "react";
import "./workspaceTabMotion.css";

type Cell = ReactElement<HTMLAttributes<HTMLDivElement>>;
interface ClosingCell {
  element: Cell;
  index: number;
}

/** Keep the outgoing cell in the flex row while its neighbors take up its space. */
export function AnimatedWorkspaceTabs({
  children,
  onSettled,
}: {
  children: ReactNode;
  onSettled: () => void;
}) {
  const cells = useMemo(() => Children.toArray(children) as Cell[], [children]);
  const [previous, setPrevious] = useState(cells);
  const [closing, setClosing] = useState<ClosingCell[]>([]);
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  if (cells !== previous) {
    setPrevious(cells);
    if (
      cells.length !== previous.length ||
      cells.some((cell, index) => cell.key !== previous[index]?.key)
    ) {
      const live = new Set(cells.map((cell) => cell.key));
      const former = [...previous];
      for (const { element, index } of closing)
        former.splice(index, 0, element);
      setClosing(
        former.flatMap((element, index) =>
          live.has(element.key) ? [] : [{ element, index }],
        ),
      );
    }
  }

  // A background document can suspend animation events.
  useEffect(() => {
    if (!closing.length) return;
    const timer = window.setTimeout(() => setClosing([]), 250);
    return () => window.clearTimeout(timer);
  }, [closing]);

  const row = cells.map((cell) =>
    cloneElement(cell, {
      className: `${cell.props.className} ${mounted ? "workspace-tab-live" : ""}`,
      onTransitionEnd: (event) => {
        if (
          event.target === event.currentTarget &&
          event.propertyName === "flex-grow"
        )
          onSettled();
      },
    }),
  );
  for (const { element, index } of closing) {
    row.splice(
      index,
      0,
      cloneElement(element, {
        inert: true,
        role: "presentation",
        "aria-hidden": true,
        tabIndex: -1,
        draggable: false,
        className: `${element.props.className} workspace-tab-closing`,
        onTransitionEnd: (event) => {
          if (
            event.target !== event.currentTarget ||
            event.propertyName !== "flex-grow"
          )
            return;
          setClosing((rest) =>
            rest.filter((cell) => cell.element.key !== element.key),
          );
          onSettled();
        },
      }),
    );
  }
  return row;
}
