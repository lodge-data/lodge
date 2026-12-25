import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const id = "virtual:lodge-app-tailwind-base";

/** Use the same Tailwind foundation in the editor and the server compiler. */
export function appTailwindBase(root) {
  return {
    name: "lodge-app-tailwind-base",
    resolveId(value) { return value === id ? `\0${id}` : null; },
    load(value) {
      if (value !== `\0${id}`) return null;
      const css = ["theme.css", "preflight.css"]
        .map((file) => readFileSync(resolve(root, "node_modules/tailwindcss", file), "utf8"))
        .join("\n");
      return `export default ${JSON.stringify(css)};`;
    },
  };
}
