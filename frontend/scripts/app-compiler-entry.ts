import { compileAppSource } from "../src/modules/app-workspace/appCompiler";
import { restrictedCompilerFetch } from "./app-compiler-fetch";

// A server must reject redirects before connecting to their destination.
globalThis.fetch = restrictedCompilerFetch(globalThis.fetch);

async function main() {
  let input = "";
  for await (const chunk of process.stdin) input += chunk.toString();
  const { source_files, dependencies } = JSON.parse(input);
  const result = await compileAppSource(source_files, dependencies);
  process.stdout.write(JSON.stringify(result));
}

main().catch((error) => {
  process.stderr.write(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
});
