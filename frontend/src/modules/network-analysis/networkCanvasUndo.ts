export type NodePositionCommit = Array<{
  nodeId: string;
  position: [number, number];
}>;

export function buildSingleNodeDragPositionCommit(
  node: { id?: string | number; x?: number; y?: number },
  translate: { x: number; y: number } | undefined,
): { before: NodePositionCommit; after: NodePositionCommit } | null {
  const id = node.id != null ? String(node.id) : "";
  if (!id || !translate || (translate.x === 0 && translate.y === 0))
    return null;
  if (typeof node.x !== "number" || typeof node.y !== "number") return null;
  return {
    before: [
      { nodeId: id, position: [node.x - translate.x, node.y - translate.y] },
    ],
    after: [{ nodeId: id, position: [node.x, node.y] }],
  };
}
