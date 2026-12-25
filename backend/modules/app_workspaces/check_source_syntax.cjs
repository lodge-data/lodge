const fs = require("node:fs");

async function checkSource() {
  // Use the same in-process WASM parser as preview, within the bounded Node process.
  globalThis.self = globalThis;
  const esbuild = require("esbuild-wasm/lib/browser.js");
  const wasmModule = await WebAssembly.compile(
    fs.readFileSync(require.resolve("esbuild-wasm/esbuild.wasm")),
  );
  await esbuild.initialize({ wasmModule, worker: false });
  const files = JSON.parse(fs.readFileSync(0, "utf8"));

  for (const [path, source] of Object.entries(files)) {
    const extension = path.split(".").pop();
    const loader = ["tsx", "ts", "jsx"].includes(extension) ? extension : "js";
    try {
      await esbuild.transform(source, { loader, logLevel: "silent" });
    } catch (error) {
      const diagnostic = error.errors?.[0];
      if (!diagnostic?.location) throw error;
      const { line, column } = diagnostic.location;
      process.stdout.write(`${path}:${line}:${column + 1}: ${diagnostic.text}`);
      process.exitCode = 1;
      break;
    }
  }
  await esbuild.stop();
}

checkSource().catch(() => {
  process.exitCode = 2;
});
