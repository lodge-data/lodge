/** Which side of the item under the pointer a dragged item lands on. */
export type DropEdge = "before" | "after";

/** The half of a horizontally laid out item the pointer is over. */
export function dropEdgeAt(rect: DOMRect, clientX: number): DropEdge {
  return clientX < rect.left + rect.width / 2 ? "before" : "after";
}

/**
 * ``ids`` with ``draggedId`` moved to the ``edge`` side of ``targetId``.
 * Returns ``ids`` unchanged when the target is not in the list.
 */
export function moveIdTo(
  ids: string[],
  draggedId: string,
  targetId: string,
  edge: DropEdge,
): string[] {
  const withoutDragged = ids.filter((id) => id !== draggedId);
  const targetIndex = withoutDragged.indexOf(targetId);
  if (targetIndex === -1) return ids;
  const insertIndex = edge === "before" ? targetIndex : targetIndex + 1;
  return [
    ...withoutDragged.slice(0, insertIndex),
    draggedId,
    ...withoutDragged.slice(insertIndex),
  ];
}
