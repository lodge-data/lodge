/**
 * Bounded top-K selection over node indices.
 *
 * Every place a view picks "the most prominent few" out of a window used to
 * rank the whole window first: an ``Array.prototype.sort`` over every node to
 * take 60 labels. At a 200k-node window that is millions of comparisons to
 * choose a few dozen things, re-run on every pan.
 *
 * A bounded min-heap of size K does it in one pass with at most K live
 * entries. The heap holds the K best seen so far and its root is the weakest
 * of them, so a node that cannot beat the root is rejected on a single
 * comparison.
 *
 * ``admit`` exists for the label case, where establishing eligibility means
 * decoding a string out of the packed artifact. It runs ONLY for an index that
 * already beats the threshold, so a 200k-node window pays for a few dozen
 * decodes instead of 200k of them.
 */

export interface SelectTopIndicesArgs {
  /** Number of indices to scan, ``[0, count)``. */
  count: number;
  /** Rank for an index; higher wins. */
  scoreAt: (index: number) => number;
  /** Maximum indices to return. */
  limit: number;
  /** Cheap filter, evaluated for every index before its score is read. */
  eligible?: (index: number) => boolean;
  /** Expensive filter, evaluated only for an index that beats the running
   *  threshold. */
  admit?: (index: number) => boolean;
}

/**
 * The ``limit`` highest-scoring eligible indices, highest first.
 *
 * Ties keep the earlier index: a later node has to strictly beat the weakest
 * held entry to displace it. The artifact's node order is stable for a given
 * window, so the same window selects the same nodes every render, and labels
 * do not shuffle between two equally sized facilities on an unrelated
 * re-render.
 */
export function selectTopIndices({
  count,
  scoreAt,
  limit,
  eligible,
  admit,
}: SelectTopIndicesArgs): number[] {
  if (limit <= 0 || count <= 0) return [];
  const capacity = Math.min(limit, count);
  const heapIndices = new Int32Array(capacity);
  const heapScores = new Float64Array(capacity);
  let size = 0;

  const swap = (a: number, b: number) => {
    const index = heapIndices[a];
    const score = heapScores[a];
    heapIndices[a] = heapIndices[b];
    heapScores[a] = heapScores[b];
    heapIndices[b] = index;
    heapScores[b] = score;
  };

  const siftUp = (start: number) => {
    let child = start;
    while (child > 0) {
      const parent = (child - 1) >> 1;
      if (heapScores[parent] <= heapScores[child]) break;
      swap(parent, child);
      child = parent;
    }
  };

  const siftDown = (start: number) => {
    let parent = start;
    for (;;) {
      const left = parent * 2 + 1;
      if (left >= size) break;
      const right = left + 1;
      let smallest = left;
      if (right < size && heapScores[right] < heapScores[left]) smallest = right;
      if (heapScores[parent] <= heapScores[smallest]) break;
      swap(parent, smallest);
      parent = smallest;
    }
  };

  for (let index = 0; index < count; index += 1) {
    if (eligible && !eligible(index)) continue;
    const score = scoreAt(index);
    if (!Number.isFinite(score)) continue;
    if (size === capacity && score <= heapScores[0]) continue;
    if (admit && !admit(index)) continue;
    if (size < capacity) {
      heapIndices[size] = index;
      heapScores[size] = score;
      size += 1;
      siftUp(size - 1);
    } else {
      heapIndices[0] = index;
      heapScores[0] = score;
      siftDown(0);
    }
  }

  // Repeated root extraction empties the heap in ascending order, so filling
  // the result back to front returns it highest first.
  const selected = new Array<number>(size);
  for (let remaining = size; remaining > 0; remaining -= 1) {
    selected[remaining - 1] = heapIndices[0];
    size -= 1;
    if (size > 0) {
      heapIndices[0] = heapIndices[size];
      heapScores[0] = heapScores[size];
      siftDown(0);
    }
  }
  return selected;
}
