import { resolve } from "node:path";
import { defineConfig } from "vite";

const here = import.meta.dirname;

// The demo serves precomputed graphs from demo/data (see the README for how to
// generate them). Port and host come from the environment so a benchmark run
// can pin them.
export default defineConfig({
  root: here,
  publicDir: resolve(here, "data"),
  server: {
    host: "127.0.0.1",
    port: Number(process.env.GPU_GRAPH_DEMO_PORT ?? 21168),
    strictPort: true,
  },
  build: { outDir: resolve(here, "dist"), emptyOutDir: true },
});
