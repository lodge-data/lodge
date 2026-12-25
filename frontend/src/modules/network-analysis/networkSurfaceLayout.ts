export function networkGridClass(graphCount: number): string {
  if (graphCount <= 1) return "grid-cols-1 grid-rows-1";
  if (graphCount === 3) return "grid-cols-2 grid-rows-2";
  if (graphCount >= 4) return "grid-cols-2 grid-rows-2";
  return "grid-cols-2 grid-rows-1";
}

export function networkGridItemClass(
  graphCount: number,
  index: number,
): string {
  return graphCount === 3 && index === 0 ? "row-span-2" : "";
}

export function networkPanelDefaults() {
  return {
    gridSize: "100%",
    detailSize: "32%",
  };
}
