import { useState } from "react";

/** Apps have their own presentation preference; ordinary files retain theirs. */
export function useLibraryLayout(apps: boolean) {
  const [layouts, setLayouts] = useState(() => ({
    files: localStorage.getItem("lodge.library.layout") === "grid",
    apps: localStorage.getItem("lodge.library.apps.layout") !== "list",
  }));
  const collection = apps ? "apps" : "files";
  const grid = layouts[collection];
  const chooseGrid = (value: boolean) => {
    localStorage.setItem(
      apps ? "lodge.library.apps.layout" : "lodge.library.layout",
      value ? "grid" : "list",
    );
    setLayouts((previous) => ({ ...previous, [collection]: value }));
  };
  return { grid, chooseGrid, toggleGrid: () => chooseGrid(!grid) };
}
