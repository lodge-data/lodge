import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import ts from "typescript";

const root = process.cwd();
const write = process.argv.includes("--write");
const configPath = ts.findConfigFile(
  root,
  ts.sys.fileExists,
  "tsconfig.app.json",
);
if (!configPath) throw new Error("tsconfig.app.json was not found");
const config = ts.readConfigFile(configPath, ts.sys.readFile);
const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, root);
const program = ts.createProgram(parsed.fileNames, parsed.options);
const checker = program.getTypeChecker();
const methodNames = new Set([
  "includes",
  "localeCompare",
  "startsWith",
  "endsWith",
  "toLocaleLowerCase",
  "toLocaleUpperCase",
  "toLowerCase",
  "toUpperCase",
  "trim",
]);

function isLocalized(type) {
  if (checker.typeToString(type) === "LocalizedText") return true;
  if (type.isUnionOrIntersection()) return type.types.some(isLocalized);
  return false;
}

function insideTranslator(node) {
  let current = node.parent;
  while (current && !ts.isSourceFile(current)) {
    if (
      ts.isCallExpression(current) &&
      ts.isIdentifier(current.expression) &&
      ["i18nT", "i18nRich", "sourceText", "t", "translate"].includes(
        current.expression.text,
      )
    )
      return true;
    current = current.parent;
  }
  return false;
}

function componentBody(node) {
  let current = node.parent;
  while (current && !ts.isSourceFile(current)) {
    if (
      ts.isFunctionLike(current) &&
      current.body &&
      ts.isBlock(current.body)
    ) {
      const name =
        current.name && ts.isIdentifier(current.name)
          ? current.name.text
          : ts.isVariableDeclaration(current.parent) &&
              ts.isIdentifier(current.parent.name)
            ? current.parent.name.text
            : null;
      if (name && (/^[A-Z]/.test(name) || /^use[A-Z]/.test(name))) {
        return current.body;
      }
    }
    current = current.parent;
  }
  return null;
}

function hasDirectHook(body) {
  return body.statements.some(
    (statement) =>
      ts.isVariableStatement(statement) &&
      statement.getText().includes("i18nT") &&
      statement.getText().includes("useI18n"),
  );
}

let useCount = 0;
let fileCount = 0;
const unresolved = [];
for (const sourceFile of program.getSourceFiles()) {
  const filePath = sourceFile.fileName;
  if (
    !filePath.startsWith(path.join(root, "src") + path.sep) ||
    /(?:^|\/)__tests__(?:\/|$)|\.(?:spec|test|stories)\.[jt]sx?$/.test(filePath)
  )
    continue;
  const sourceText = sourceFile.getFullText();
  const edits = [];
  const bodies = new Set();

  function add(expression) {
    if (insideTranslator(expression)) return;
    const body = componentBody(expression);
    const line =
      sourceFile.getLineAndCharacterOfPosition(expression.getStart()).line + 1;
    if (!body) {
      unresolved.push(`${path.relative(root, filePath)}:${line}`);
      return;
    }
    bodies.add(body);
    edits.push({
      start: expression.getStart(sourceFile),
      end: expression.getEnd(),
      text: `i18nT(${expression.getText(sourceFile)})`,
    });
  }

  function visit(node) {
    if (
      ts.isJsxExpression(node) &&
      node.expression &&
      isLocalized(checker.getTypeAtLocation(node.expression))
    ) {
      add(node.expression);
      return;
    }
    if (
      ts.isTemplateSpan(node) &&
      isLocalized(checker.getTypeAtLocation(node.expression))
    ) {
      add(node.expression);
      return;
    }
    if (
      ts.isPropertyAccessExpression(node) &&
      methodNames.has(node.name.text) &&
      isLocalized(checker.getTypeAtLocation(node.expression))
    ) {
      add(node.expression);
      return;
    }
    // Nullish fallback preserves the LocalizedText union for translation at the
    // presentation boundary; it does not coerce or compare the descriptor.
    if (
      ts.isBinaryExpression(node) &&
      ![
        ts.SyntaxKind.QuestionQuestionToken,
        ts.SyntaxKind.BarBarToken,
        ts.SyntaxKind.AmpersandAmpersandToken,
      ].includes(node.operatorToken.kind)
    ) {
      if (isLocalized(checker.getTypeAtLocation(node.left))) add(node.left);
      if (isLocalized(checker.getTypeAtLocation(node.right))) add(node.right);
    }
    ts.forEachChild(node, visit);
  }
  visit(sourceFile);
  if (edits.length === 0) continue;

  if (!sourceText.includes("useI18n")) {
    const imports = sourceFile.statements.filter(ts.isImportDeclaration);
    const point = imports.at(-1)?.getEnd() ?? 0;
    edits.push({
      start: point,
      end: point,
      text: '\nimport { useI18n } from "@/lib/i18n";\n',
    });
  }
  for (const body of bodies) {
    if (hasDirectHook(body)) continue;
    edits.push({
      start: body.getStart(sourceFile) + 1,
      end: body.getStart(sourceFile) + 1,
      text: "\n  const { t: i18nT } = useI18n();",
    });
  }
  if (write) {
    let output = sourceText;
    for (const edit of edits.sort((a, b) => b.start - a.start)) {
      output = output.slice(0, edit.start) + edit.text + output.slice(edit.end);
    }
    fs.writeFileSync(filePath, output);
  }
  useCount += edits.length;
  fileCount += 1;
}

console.log(
  `${write ? "Localized" : "Found"} ${useCount} metadata uses across ${fileCount} files.`,
);
if (unresolved.length) {
  console.error(
    `Unresolved localized metadata uses:\n${unresolved.join("\n")}`,
  );
  process.exitCode = 1;
}
if (!write && useCount > 0) process.exitCode = 1;
