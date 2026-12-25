import type { LineageEdge } from "./api";
import type { LineageNodeData } from "./AssetLineageGraphModel";
import { RUNS_EDGE_TYPE } from "./lineagePipelineGroups";

/** The key every lineage view gives an asset. */
export function lineageNodeKey(kind: string, id: string): string {
  return `${kind}:${id}`;
}

/** Each asset's key to the keys of the assets that feed it. */
function feedersByKey(edges: readonly LineageEdge[]): Map<string, string[]> {
  const feeders = new Map<string, string[]>();
  for (const edge of edges) {
    const down = lineageNodeKey(edge.downstream_kind, edge.downstream_id);
    const list = feeders.get(down) ?? [];
    list.push(lineageNodeKey(edge.upstream_kind, edge.upstream_id));
    feeders.set(down, list);
  }
  return feeders;
}

/** An asset as copy grouping sees it. */
interface CopyCandidate {
  key: string;
  kind: string;
  name: string | null;
  accessible: boolean;
}

/**
 * Assets of one kind and name fed by exactly the same assets: the copies one
 * source writes on every run, such as a synced spreadsheet's snapshots. Each
 * group of two or more is keyed by its first member and lists every member,
 * first member included, in key order. Unnamed and restricted assets are
 * never grouped, since nothing shows they are copies.
 */
function copyGroups(
  candidates: Iterable<CopyCandidate>,
  feeders: ReadonlyMap<string, readonly string[]>,
): Map<string, string[]> {
  const bySignature = new Map<string, string[]>();
  for (const candidate of candidates) {
    if (!candidate.accessible || candidate.name === null) continue;
    const fedBy = [...new Set(feeders.get(candidate.key) ?? [])].sort();
    const signature = JSON.stringify([candidate.kind, candidate.name, fedBy]);
    const members = bySignature.get(signature) ?? [];
    members.push(candidate.key);
    bySignature.set(signature, members);
  }
  const groups = new Map<string, string[]>();
  for (const members of bySignature.values()) {
    if (members.length < 2) continue;
    members.sort();
    groups.set(members[0] as string, members);
  }
  return groups;
}

/**
 * Group a graph's copies, mark each group's first member with them, and map
 * every copy of a folded group to that member. `excluded` assets never group.
 */
export function foldCopies(
  byKey: Map<string, LineageNodeData>,
  edges: readonly LineageEdge[],
  excluded: (key: string) => boolean,
  expandedCopyKeys: ReadonlySet<string>,
): Map<string, string> {
  const candidates = [...byKey.entries()]
    .filter(([key]) => !excluded(key))
    .map(([key, data]) => ({ key, kind: data.kind, name: data.name, accessible: data.accessible }));
  const copyOf = new Map<string, string>();
  for (const [first, members] of copyGroups(candidates, feedersByKey(edges))) {
    const collapsed = !expandedCopyKeys.has(first);
    byKey.get(first)!.copies = { memberKeys: members, collapsed };
    if (!collapsed) continue;
    for (const member of members) copyOf.set(member, first);
  }
  return copyOf;
}

/** Aggregation key: edges that land on the same pair once members collapse. */
function aggregateEdgeId(source: string, target: string, edgeType: string): string {
  return `${source}->${target}:${edgeType}`;
}

interface VisibleLineageEdge {
  edge: LineageEdge;
  source: string;
  target: string;
}

/**
 * The edges the canvas draws. A pipeline's `runs` edges to its own members are
 * shown by nesting, not by a line. Edges into or out of a collapsed pipeline's
 * members, or a folded set of copies, land on the node they fold into; edges
 * that then join the same two nodes with the same type merge into one,
 * carrying the summed count.
 */
export function visibleLineageEdges(
  allEdges: LineageEdge[],
  byKey: ReadonlyMap<string, LineageNodeData>,
  parentOf: ReadonlyMap<string, string>,
  visibleKey: (key: string) => string,
): VisibleLineageEdge[] {
  // Keyed by the drawn pair and type, so an edge of a folded node itself and
  // its members' edges land in one line. A line with one recorded edge keeps
  // that edge's identity.
  const merged = new Map<string, VisibleLineageEdge>();
  for (const edge of allEdges) {
    const upstream = lineageNodeKey(edge.upstream_kind, edge.upstream_id);
    const downstream = lineageNodeKey(edge.downstream_kind, edge.downstream_id);
    if (!byKey.has(upstream) || !byKey.has(downstream)) continue;
    if (edge.edge_type === RUNS_EDGE_TYPE && parentOf.get(downstream) === upstream) continue;
    const source = visibleKey(upstream);
    const target = visibleKey(downstream);
    if (source === target) continue;
    const id = aggregateEdgeId(source, target, edge.edge_type);
    const existing = merged.get(id);
    if (!existing && source === upstream && target === downstream) {
      merged.set(id, { source, target, edge });
      continue;
    }
    const drawn = {
      id,
      upstream_kind: byKey.get(source)!.kind,
      upstream_id: byKey.get(source)!.id,
      downstream_kind: byKey.get(target)!.kind,
      downstream_id: byKey.get(target)!.id,
    };
    merged.set(id, {
      source,
      target,
      edge: existing
        ? {
            ...existing.edge,
            ...drawn,
            edge_count: existing.edge.edge_count + edge.edge_count,
            has_locator_provenance:
              existing.edge.has_locator_provenance || edge.has_locator_provenance,
            granular_edge_sample_id: null,
          }
        : { ...edge, ...drawn },
    });
  }
  return [...merged.values()];
}

/** Inputs folded into one node: the ones not on the path being followed. */
interface OtherInputsFold {
  /** The node every folded input is drawn as, its first direct input by key. */
  representative: string;
  /** The inputs that feed the followed asset directly. */
  directKeys: readonly string[];
  /** Everything upstream of those that only reaches the path through them. */
  upstreamKeys: readonly string[];
}

/**
 * Fold every input of the followed assets that is not followed itself into
 * one node per followed asset, with everything upstream of it. Opening a fold
 * (its representative in `opened`) follows those inputs too, so their own
 * other inputs fold one step further up. Returns each folded key's
 * representative and each fold by representative.
 */
function foldOtherInputs(
  keys: ReadonlySet<string>,
  feeders: ReadonlyMap<string, readonly string[]>,
  followed: ReadonlySet<string>,
  opened: ReadonlySet<string>,
): { foldOf: Map<string, string>; folds: Map<string, OtherInputsFold>; path: Set<string> } {
  const inputsOf = (key: string) =>
    [...new Set(feeders.get(key) ?? [])].filter((input) => keys.has(input) && input !== key).sort();
  const path = new Set([...followed].filter((key) => keys.has(key)));
  let folds = new Map<string, OtherInputsFold>();
  // Opening a fold adds its inputs to the path; repeat until nothing opens.
  for (let changed = true; changed; ) {
    changed = false;
    folds = new Map();
    const claimed = new Set<string>();
    for (const key of [...path].sort()) {
      const direct = inputsOf(key).filter((input) => !path.has(input) && !claimed.has(input));
      if (direct.length === 0) continue;
      const representative = direct[0] as string;
      if (opened.has(representative)) {
        for (const input of direct) path.add(input);
        changed = true;
        break;
      }
      for (const input of direct) claimed.add(input);
      folds.set(representative, { representative, directKeys: direct, upstreamKeys: [] });
    }
    if (changed) continue;
    for (const fold of folds.values()) {
      const upstream: string[] = [];
      const queue = [...fold.directKeys];
      while (queue.length > 0) {
        for (const input of inputsOf(queue.pop() as string)) {
          if (path.has(input) || claimed.has(input)) continue;
          claimed.add(input);
          upstream.push(input);
          queue.push(input);
        }
      }
      folds.set(fold.representative, { ...fold, upstreamKeys: upstream });
    }
  }
  const foldOf = new Map<string, string>();
  for (const fold of folds.values()) {
    for (const key of [...fold.directKeys, ...fold.upstreamKeys]) foldOf.set(key, fold.representative);
  }
  return { foldOf, folds, path };
}

/**
 * Fold, in a graph whose pipelines may be folded, every input off the
 * followed path. Works on the nodes as drawn: a folded pipeline is one node.
 * Marks each fold's representative and each opened one on `byKey`, and
 * returns where each drawn node is folded to.
 */
export function foldOffPath(
  byKey: Map<string, LineageNodeData>,
  edges: readonly LineageEdge[],
  drawnKey: (key: string) => string,
  kept: ReadonlySet<string>,
  followed: ReadonlySet<string>,
  opened: ReadonlySet<string>,
): Map<string, string> {
  const drawn = new Set([...byKey.keys()].map(drawnKey));
  const feeders = new Map<string, string[]>();
  for (const [down, ups] of feedersByKey(edges)) {
    const target = drawnKey(down);
    const list = feeders.get(target) ?? [];
    for (const up of ups) if (drawnKey(up) !== target) list.push(drawnKey(up));
    feeders.set(target, list);
  }
  const start = new Set([...kept, ...[...followed].map(drawnKey)]);
  const { foldOf, folds, path } = foldOtherInputs(drawn, feeders, start, opened);
  for (const fold of folds.values()) {
    byKey.get(fold.representative)!.others = {
      memberKeys: fold.directKeys,
      upstreamCount: fold.upstreamKeys.length,
      collapsed: true,
    };
  }
  for (const key of opened) {
    const data = byKey.get(key);
    if (data && path.has(key) && !followed.has(key)) {
      data.others = { memberKeys: [key], upstreamCount: 0, collapsed: false };
    }
  }
  return foldOf;
}
