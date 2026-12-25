import { build } from "esbuild";
import { readFile, writeFile } from "node:fs/promises";
import { Script } from "node:vm";

const result = await build({
  entryPoints: ["view.js"],
  bundle: true,
  format: "iife",
  minify: true,
  write: false,
  platform: "browser",
  target: "es2022",
});
const script = result.outputFiles[0].text
  .replaceAll("</script", "<\\/script")
  .replace(/^[\t ]+$/gm, "");
const html = (await readFile("template.html", "utf8")).replace(
  "<!-- SCRIPT -->", () => `<script>${script}</script>`,
);
const scriptStart = html.indexOf("<script>") + "<script>".length;
const scriptEnd = html.lastIndexOf("</script>");
if (scriptStart < "<script>".length || scriptEnd < scriptStart) {
  throw new Error("MCP progress view is missing its script");
}
new Script(html.slice(scriptStart, scriptEnd));
if (process.argv.includes("--check")) {
  if (html !== await readFile("work-progress.html", "utf8")) {
    throw new Error("MCP progress view is out of date; run npm run build");
  }
} else {
  await writeFile("work-progress.html", html);
}
