import { createRequire } from "node:module";
import { build, type Plugin } from "vite";

const require = createRequire(import.meta.url);
const MODULE_ID = "virtual:lodge-map-worker";

/** Opaque app frames can run classic blob workers, but not module workers. */
export function maplibreWorkerPlugin(): Plugin {
  let source: Promise<string> | undefined;
  return {
    name: "lodge-map-worker",
    resolveId(id) {
      if (id === MODULE_ID) return `\0${MODULE_ID}`;
    },
    async load(id) {
      if (id !== `\0${MODULE_ID}`) return;
      source ??= (async () => {
        const result = await build({
          configFile: false,
          logLevel: "warn",
          build: {
            write: false,
            lib: {
              entry: require.resolve("maplibre-gl/dist/maplibre-gl-worker.mjs"),
              name: "LodgeMapWorker",
              formats: ["iife"],
            },
          },
        });
        const outputs = Array.isArray(result) ? result : [result];
        const chunk = outputs.flatMap((output) => "output" in output ? output.output : [])
          .find((output) => output.type === "chunk");
        if (!chunk || chunk.type !== "chunk") throw new Error("Map worker bundle is missing");
        return chunk.code;
      })();
      return `export default ${JSON.stringify(await source)};`;
    },
  };
}
