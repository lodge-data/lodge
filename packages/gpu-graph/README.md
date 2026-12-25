# gpu-graph

[![npm](https://img.shields.io/npm/v/@lodge-labs/gpu-graph)](https://www.npmjs.com/package/@lodge-labs/gpu-graph)
[![ci](https://github.com/lodge-data/gpu-graph/actions/workflows/ci.yml/badge.svg)](https://github.com/lodge-data/gpu-graph/actions/workflows/ci.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Draw and explore million-node graphs in the browser at full frame rate.

![A 1,000,000-node graph drawn by gpu-graph](docs/screenshot.png)

gpu-graph is a WebGL graph visualization library for large networks, built on
deck.gl. It does three things:

1. **Typed-array rendering.** Nodes, edges and labels go to the GPU as flat
   `Float32Array` and `Uint8Array` columns. There is no object per node, so a
   frame costs the same whether the arrays came from a file, a worker or a
   server.
2. **Viewport streaming.** The browser never has to hold the whole graph. As
   the camera moves, the renderer asks a data source for the most important
   nodes inside the visible area, up to a budget, and the edges among them.
   Importance is one global rank computed with the layout, so a hub that is
   visible in one window stays visible in the next one.
3. **Layout precompute.** A multilevel force layout runs once, ahead of time,
   in Node. It writes positions and ranks to a compact binary file (`.ggraph`)
   that the browser loads without parsing.

It is used in production by [Lodge](https://lodgelabs.ai), where it draws
operational knowledge graphs of hundreds of thousands of records streamed from
Postgres.

## Why

Most graph libraries keep every node as an object in the browser and lay the
graph out there. That is the right design up to tens of thousands of nodes.
Past that, the browser runs out of time on layout and out of memory on
objects, long before the GPU runs out of room to draw.

gpu-graph splits the work the other way. Layout happens once, ahead of time.
The browser draws only the part of the graph that fits on screen, picked by a
rank that is the same everywhere, so zooming feels continuous and a graph of
any size costs about the same per frame. The source of that window can be a
file in memory or a query against your own database.

## Install

```bash
npm install @lodge-labs/gpu-graph @deck.gl/core @deck.gl/layers
```

`@deck.gl/core` and `@deck.gl/layers` 9.3 or newer are peer dependencies. The
package ships ES modules with TypeScript types. The layout command needs
Node 22.6 or newer.

## Quickstart

Make a Vite app, add the package and lay out a 200,000-node test graph into
its `public/` folder:

```bash
npm create vite@9.4.0 my-graph -- --template vanilla-ts --no-interactive
cd my-graph
npm install @lodge-labs/gpu-graph @deck.gl/core @deck.gl/layers
npx gpu-graph-layout --synthetic 200000 -o public/graph.ggraph
```

Replace `src/main.ts` with:

```ts
import { createInMemoryWindowSource, decodeGraph, GpuGraph } from "@lodge-labs/gpu-graph";

const container = document.createElement("div");
container.style.cssText = "position: fixed; inset: 0; background: #0b0e17";
document.body.replaceChildren(container);

const bytes = await (await fetch("/graph.ggraph")).arrayBuffer();

new GpuGraph({
  container,
  source: createInMemoryWindowSource(decodeGraph(bytes)),
  onNodeClick: (node) => console.log(node),
});
```

Then run `npm run dev` and open the address it prints. Drag to pan, scroll to
zoom and click a node to log it. To lay out your own graph instead, see
[Precomputing a layout](#precomputing-a-layout).

## API

### `new GpuGraph(options)`

Creates the renderer inside `options.container` and fits the view to the
source's extent.

| Option | Default | |
| --- | --- | --- |
| `container` | required | An `HTMLDivElement` with a size. The canvas fills it and follows its resizes. |
| `source` | required | A `GraphWindowSource`, see below. |
| `maxNodes` | 100,000 | Most nodes drawn at once. |
| `maxEdges` | 200,000 | Most edges drawn at once. |
| `labels` | `true` | Draw decluttered labels for the most important nodes. |
| `directed` | `false` | Draw arrowheads, on small windows only. |
| `edgeLimitForZoom` | thins far out | `(zoom) => number \| null`. Edges drawn at a zoom level, `null` for all. |
| `onNodeClick`, `onNodeHover` | none | Receive a `GpuGraphNodeEvent` (`id`, `index`, `label`, `x`, `y`) or `null`. |
| `onWindow` | none | Called with each drawn `GraphWindow` and the current stats. |
| `onError` | `console.error` | Called when the WebGL device or a window request fails. |

Methods:

| Method | |
| --- | --- |
| `fit()` | Fit the view to the whole graph. |
| `setView({ x, y, zoom })` | Move the camera. |
| `setBudget(maxNodes, maxEdges)` | Change the budget and re-request the window. |
| `setEdgeLimitForZoom(policy)` | Replace the edge thinning policy, `null` to draw every edge. |
| `stats()` | Nodes loaded, edges drawn, fps, p50 and p95 frame time, last window time and zoom. |
| `isSettled()` | True when no window request is waiting or in flight. |
| `redraw()` | Force a redraw. |
| `destroy()` | Release the canvas, the WebGL context and pending requests. |

### `GraphWindowSource`

```ts
interface GraphWindowSource {
  extent(): Promise<ViewportBounds | null>;
  fetchWindow(request: {
    bounds: ViewportBounds;
    maxNodes: number;
    maxEdges: number;
    signal?: AbortSignal;
  }): Promise<GraphWindow>;
}
```

A `GraphWindow` holds `nodeCount`, `ids` (`Uint32Array`), `positions`
(`Float32Array`, x and y per node), `edgeCount`, `edges` (`Uint32Array`, two
window-local indices per edge) and `hasMore`. Optional columns are `radii`,
`colors` (RGBA bytes), `categories` (palette indices) and `labelAt(index)`.

`createInMemoryWindowSource(graph)` answers windows from a graph held in
memory, such as the result of `decodeGraph`. It ranks once, then each window
costs a scan of the visible nodes in rank order.

### Files and layout

- `decodeGraph(bytes)` and `encodeGraph(graph)` read and write `.ggraph`.
- `syntheticGraph({ nodeCount, seed })` makes a clustered test graph.
- `layoutGraph(nodeCount, edges, { onProgress })` from
  `@lodge-labs/gpu-graph/layout` returns `positions` and `lodRank`.

The package also exports the parts `GpuGraph` is built from (deck.gl layer
builders, label declutter, camera fitting, lasso selection, tile math), for
callers that build their own canvas, such as a React component, on the same
pieces. Their types are in the shipped `.d.ts` files.

## Streaming from your own backend

A data source answers one question: which nodes matter most inside this box,
up to this many, and which edges join them.

```ts
import type { GraphWindowSource } from "@lodge-labs/gpu-graph";

const source: GraphWindowSource = {
  extent: async () => ({ minX: -5000, minY: -5000, maxX: 5000, maxY: 5000 }),
  fetchWindow: async ({ bounds, maxNodes, maxEdges, signal }) => {
    const response = await fetch(`/api/window?${new URLSearchParams({
      minX: String(bounds.minX),
      minY: String(bounds.minY),
      maxX: String(bounds.maxX),
      maxY: String(bounds.maxY),
      maxNodes: String(maxNodes),
      maxEdges: String(maxEdges),
    })}`, { signal });
    // Your format: typed arrays for ids, positions and edges (see GraphWindow).
    return parseWindow(await response.arrayBuffer());
  },
};
```

With positions and ranks stored next to the graph, the server side of that
request is one indexed query:

```sql
SELECT id, x, y FROM nodes
WHERE x BETWEEN $1 AND $3 AND y BETWEEN $2 AND $4
ORDER BY lod_rank
LIMIT $5;
```

The renderer quantizes camera bounds to tiles larger than the screen, debounces
requests by 80 ms, aborts superseded ones, tolerates responses that arrive out
of order and keeps a small tile cache, so a source only has to answer the query.

## Precomputing a layout

```bash
npx gpu-graph-layout edges.csv -o graph.ggraph --nodes nodes.csv
```

`edges.csv` is `source,target` per line with any string ids. `nodes.csv` is
optional and holds `id,label[,category]`. The same layout is available as a
library from `@lodge-labs/gpu-graph/layout`:

```ts
import { layoutGraph } from "@lodge-labs/gpu-graph/layout";

const { positions, lodRank } = layoutGraph(nodeCount, edgePairs);
```

The layout splits the graph into connected components, contracts each large
one by repeatedly merging mutually heaviest neighbours, runs d3-force on the
coarsest level and refines back down level by level. Components are packed
on a sunflower spiral, largest in the middle. The rank it writes is degree
order, which is what decides who survives a budget.

## Browser support

gpu-graph needs WebGL 2, which deck.gl 9 requires. That covers current Chrome,
Edge, Firefox and Safari (15 and newer) on desktop, and recent mobile Safari
and Chrome. `isWebglAvailable()` reports whether a browser can create a
context, so you can show a fallback instead of a blank canvas.

This release was tested in Google Chrome on macOS (Apple GPU) and in headless
Chromium in CI. Firefox and Safari use the same deck.gl WebGL 2 path but were
not tested for this release. The benchmark numbers below come from Chrome.

## Performance

Measured on 2026-11-28 with `npm run bench`, three runs per graph. All three
runs agreed to within 1 fps.

- Machine: MacBook with Apple M5 (10-core GPU, 16 GB), 120 Hz display
- Browser: Google Chrome, WebGL 2 through ANGLE on Metal
- Canvas: 1440 x 900 CSS pixels at device pixel ratio 2 (2880 x 1800 drawn)
- Camera path: 8 seconds, zooming in five levels on a drifting point and back
  out, so every frame moves the camera and every frame is a real draw

| Graph | Mode | Drawn every frame | Frame rate | p50 | p95 | p99 |
| --- | --- | --- | --- | --- | --- | --- |
| 100K nodes, 208K edges | stream | 100,000 nodes, 3,000 edges | 120 fps | 8.3 ms | 9.8 ms | 10.3 ms |
| 100K nodes, 208K edges | everything | 100,000 nodes, 207,292 edges | 109 fps | 8.3 ms | 16.7 ms | 25.0 ms |
| 1M nodes, 2.08M edges | stream | 100,000 nodes, 3,000 edges | 120 fps | 8.3 ms | 9.8 ms | 10.3 ms |
| 1M nodes, 2.08M edges | everything | 1,000,000 nodes, 2,077,576 edges | 35 fps | 16.7 ms | 83 to 92 ms | 195 to 209 ms |

**Stream** is the default: a budget of 100,000 nodes and 200,000 edges, with
edge drawing thinned at low zoom where edges would only be a grey haze.
**Everything** draws the whole graph on every frame. The demo hands the
renderer one whole-graph window and turns edge thinning off, so this row is
the raw cost of the draw with no streaming in it.

120 fps is the display's refresh rate, so the streamed rows are capped by the
screen, not by the renderer. Drawing all 3 million primitives of the 1M graph
on every frame works, but at 35 fps with a long tail it is not smooth on this
laptop. That is why streaming is the default.

Other numbers from the same runs:

| | 100K graph | 1M graph |
| --- | --- | --- |
| `.ggraph` file size | 4.7 MB | 48.1 MB |
| Decode (zero-copy) | 1 ms | 3 to 4 ms |
| Build the in-memory index | 11 to 14 ms | 111 to 125 ms |
| First window drawn after load | 99 to 102 ms | 120 to 121 ms |
| Streamed window after zooming five levels in | 84 to 85 ms | 89 to 94 ms |

The streamed-window time includes the renderer's 80 ms debounce, which waits
for the camera to stop before asking for a window.

The 1M layout precompute took about two minutes (115 seconds on a busy
machine, 135 seconds on an earlier run, 11 coarsening levels, one Node
process). The 100K layout took 9 seconds. The graph is synthetic: about 500 communities with
Zipf-distributed sizes, preferential attachment inside each one, and 4% of
edges bridging nearby communities. `npm run layout -- --synthetic 1000000`
regenerates it from a seed.

### Reproduce the benchmark

```bash
npm install
npm run layout -- --synthetic 100000 -o demo/data/g100k.ggraph
npm run layout -- --synthetic 1000000 -o demo/data/g1m.ggraph
npm run demo
```

Open `http://127.0.0.1:21168/?graph=g1m` and press **Run benchmark**, or run
`npm run bench -- --graph g1m --runs 3` in a second terminal to drive a real
Chrome and write `bench/results/g1m.json`. The bench launches a visible window
on purpose: a background tab has its frames throttled, which would measure the
throttle instead of the renderer.

## Limitations

- **Positions are fixed.** Layout runs ahead of time. There is no live
  simulation, dragging nodes or editing in the browser. Relayout means
  rerunning the precompute.
- **2D only.** There is no 3D view.
- **One importance rank.** The rank is node degree from the layout step. A
  window shows the highest-ranked nodes in view, so a low-degree node you care
  about can be hidden at low zoom until you zoom in. Supply your own `lodRank`
  through `encodeGraph` to change what wins.
- **No graph algorithms.** Search, paths, communities and metrics belong in
  your own code or your backend.
- **Layout cost.** The precompute is single-threaded Node. The 1M-node,
  2M-edge test graph takes about two minutes and peaks at 1.9 GB of memory.
- **Labels are plain text** drawn by deck.gl's text layer, with no rich
  formatting.

## How it compares

All four draw large graphs on the GPU. They make different trade-offs, and
for many projects one of the others is the better choice.

| | gpu-graph | sigma.js | cosmos.gl | Graphistry |
| --- | --- | --- | --- | --- |
| Where layout runs | Ahead of time, in Node | Your code, usually graphology on the CPU | Live, on the GPU in the browser | On a GPU server |
| Graph held in the browser | A budgeted window | Whole graph | Whole graph, in GPU textures | Streamed from the server |
| Data model | Typed arrays, a window source interface | graphology objects | Typed arrays | Dataframes through the Python client and REST API |
| Interactivity on the layout | Fixed positions | Full, with plugins for drag and editing | Live simulation you can watch and steer | Full, server driven |
| Deployment | npm package | npm package | npm package | Hosted or self-managed GPU server |
| License | MIT | MIT | MIT | Commercial server, BSD Python client |

**sigma.js** is the most mature of these for interactive exploration of graphs
up to the tens of thousands of nodes. It has a rich plugin ecosystem,
node and edge programs you can customize, and graphology underneath, which
brings a large set of graph algorithms. It keeps every node as an object in
the browser, so it is not built for millions.

**cosmos.gl** runs the force simulation itself on the GPU, which nothing else
here does. If you want to watch a large graph settle, or re-run layout in the
browser as data changes, it is the right tool. The whole graph lives on the
GPU, so its ceiling is GPU memory rather than a streaming budget. It is an
OpenJS Foundation project. Cosmograph, the product built on it, has a separate
non-commercial license.

**Graphistry** moves the heavy work to a GPU server and streams the result. It
handles very large graphs and comes with an analyst workflow, Python notebooks
and investigation tooling. It is a commercial product with a hosted service,
and running it yourself means running a GPU server.

**gpu-graph** fits when the graph is too big to hold in the browser and the
layout can be computed ahead of time: a graph that lives in a database, laid
out once and explored by many people. The browser holds only what is on
screen, which is why the 1M graph draws as fast as the 100K one. What it does
not do: live layout in the browser, graph algorithms, or editing. Positions
are fixed by the precompute.

## The .ggraph format

Little-endian, every column 4-byte aligned so the browser views it in place
without copying.

| Offset | Field |
| --- | --- |
| 0 | Magic `GGRF` |
| 4 | Version (u32, currently 1) |
| 8 | Node count n (u32) |
| 12 | Edge count m (u32) |
| 16 | Flags (u32): radii 1, colors 2, categories 4, labels 8 |
| 20 | ids u32[n], positions f32[2n] as x, y, lodRank u32[n] (0 is the most important node) |
| | then, by flag: radii f32[n], colors u8[4n] as RGBA, categories u16[n] |
| | edges u32[2m] as source, target node indices |
| | if labeled: label offsets u32[n+1] and UTF-8 label bytes |

`encodeGraph` and `decodeGraph` read and write it. The decoder checks the
magic, version, every column length and every edge endpoint.

## Contributing

[Issues](https://github.com/lodge-data/gpu-graph/issues) and pull requests
are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md)
for setup, tests and what a change needs. Release notes are in
[CHANGELOG.md](CHANGELOG.md).

```bash
npm ci
npm run typecheck
npm test
npm run build
```

## License

[MIT](LICENSE), copyright Lodge Labs, Inc.
