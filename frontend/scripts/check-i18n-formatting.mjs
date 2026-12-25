import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import ts from "typescript";

const srcDir = path.join(process.cwd(), "src");
const localeMethods = new Set([
  "toLocaleString",
  "toLocaleDateString",
  "toLocaleTimeString",
]);
const intlConstructors = new Set([
  "DateTimeFormat",
  "NumberFormat",
  "RelativeTimeFormat",
]);

function walk(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const fullPath = path.join(directory, entry.name);
    if (entry.isDirectory()) return walk(fullPath);
    return /\.[jt]sx?$/.test(entry.name) ? [fullPath] : [];
  });
}

const findings = [];
for (const filePath of walk(srcDir)) {
  const source = fs.readFileSync(filePath, "utf8");
  const sourceFile = ts.createSourceFile(
    filePath,
    source,
    ts.ScriptTarget.Latest,
    true,
    filePath.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  function record(node) {
    const { line } = sourceFile.getLineAndCharacterOfPosition(node.getStart());
    findings.push(`${path.relative(process.cwd(), filePath)}:${line + 1}`);
  }
  function visit(node) {
    if (
      ts.isCallExpression(node) &&
      ts.isPropertyAccessExpression(node.expression) &&
      localeMethods.has(node.expression.name.text) &&
      (node.arguments.length === 0 ||
        node.arguments[0].getText(sourceFile) === "undefined")
    ) {
      record(node);
    }
    if (
      ts.isNewExpression(node) &&
      ts.isPropertyAccessExpression(node.expression) &&
      ts.isIdentifier(node.expression.expression) &&
      node.expression.expression.text === "Intl" &&
      intlConstructors.has(node.expression.name.text) &&
      (!node.arguments ||
        node.arguments.length === 0 ||
        node.arguments[0].getText(sourceFile) === "undefined")
    ) {
      record(node);
    }
    ts.forEachChild(node, visit);
  }
  visit(sourceFile);
}

if (findings.length) {
  console.error(`Locale-default formatting remains:\n${findings.join("\n")}`);
  process.exit(1);
}
console.log("All locale-sensitive formatting uses an explicit locale.");
