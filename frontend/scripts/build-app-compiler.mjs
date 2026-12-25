import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import { appTailwindBase } from "../appTailwindBasePlugin.mjs";

const root = resolve(fileURLToPath(new URL("..", import.meta.url)));
const outDir = resolve(process.argv[2] ?? resolve(root, "../build/app-compiler"));

await build({
  configFile: false,
  root,
  plugins: [{
    name: "lodge-app-compiler-inputs",
    enforce: "pre",
    resolveId(id) {
      if (id === "@/lib/i18n") return "\0lodge-compiler-i18n";
      if (id.startsWith("@/")) return resolve(root, "src", id.slice(2));
      return null;
    },
    load(id) {
      if (id === "\0lodge-compiler-i18n") {
        return `export function defineSourceText(message, values = {}) { return message.replace(/\\{([^{}]+)\\}/g, (match, key) => Object.hasOwn(values, key) ? String(values[key] ?? "") : match); }`;
      }
      return null;
    },
  }, appTailwindBase(root)],
  ssr: { noExternal: ["tailwindcss"] },
  build: {
    ssr: resolve(root, "scripts/app-compiler-entry.ts"),
    outDir,
    emptyOutDir: false,
    rollupOptions: {
      external: ["esbuild-wasm"],
      output: { format: "cjs", entryFileNames: "app-compiler.cjs" },
    },
  },
});
