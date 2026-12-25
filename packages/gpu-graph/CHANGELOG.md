# Changelog

All notable changes to this package are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). Until 1.0, a minor version may
change the API.

## 0.1.0

First public release.

### Added

- `GpuGraph`, a WebGL renderer on deck.gl that draws nodes, edges, arrowheads
  and decluttered labels from typed-array columns, with pan, zoom, hover and
  click.
- Viewport streaming through the `GraphWindowSource` interface: requests the
  most important nodes inside the visible area up to a node and edge budget,
  with tile quantization, an 80 ms debounce, abort of superseded requests and
  a tile cache.
- `createInMemoryWindowSource` for graphs held in the browser.
- The `.ggraph` binary format with `encodeGraph` and a zero-copy,
  bounds-checked `decodeGraph`.
- A multilevel force layout, `layoutGraph` from `@lodge-labs/gpu-graph/layout`,
  and the `gpu-graph-layout` command that turns CSV edge lists into `.ggraph`
  files.
- `syntheticGraph` for clustered test graphs of any size.
- A demo page and a browser benchmark for 100K and 1M node graphs.
