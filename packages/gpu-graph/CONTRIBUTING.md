# Contributing

Thanks for helping. Bug reports, benchmark results from other hardware and
pull requests are all welcome.

## Setup

You need Node 22.6 or newer.

```bash
npm ci
npm run typecheck
npm test
npm run build
```

## Before you open a pull request

- `npm run typecheck`, `npm test` and `npm run build` pass.
- New behavior has a test in `tests/`. The renderer's pure parts (scene
  building, streaming, tiles, labels, the format and the layout) are all
  testable without a browser. Keep new logic there when you can.
- `npm run check:consumer` passes if you changed the public API, the build or
  the README quickstart. It packs the package, runs the quickstart as written in
  a fresh Vite app and checks in a real browser that the graph draws and a node
  can be clicked. It needs a Playwright browser: `npx playwright install chromium`.
- If a change can affect frame time, run the benchmark before and after and put
  both numbers in the pull request:

  ```bash
  npm run layout -- --synthetic 1000000 -o demo/data/g1m.ggraph
  npm run demo
  npm run bench -- --graph g1m --runs 3
  ```

- Add a line to `CHANGELOG.md` under an `Unreleased` heading.

## Reporting a bug

Include the browser and version, the GPU, the graph size (nodes and edges),
what you expected and what happened. A `.ggraph` file or a
`gpu-graph-layout --synthetic` command that reproduces it helps the most.

## Design rules

- No object per node on the hot path. Data moves as typed arrays.
- The browser never needs the whole graph. Anything that only works with the
  full graph in memory belongs in a data source, not the renderer.
- Layout stays ahead of time and deterministic: the same input and seed give
  the same bytes.
