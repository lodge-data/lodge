import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { spawnSync } from "node:child_process";
import ts from "typescript";
import IntlMessageFormat from "intl-messageformat";

const root = process.cwd();
const srcDir = path.join(root, "src");
const catalogPath = path.join(srcDir, "locales", "en.json");
const checkOnly = process.argv.includes("--check");
const idPattern = /^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/;

function walk(dir) {
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...walk(fullPath));
    } else if (
      /\.(ts|tsx)$/.test(entry.name) &&
      !entry.name.endsWith(".d.ts")
    ) {
      files.push(fullPath);
    }
  }
  return files;
}

function readStringLiteral(node) {
  return ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)
    ? node.text
    : null;
}

function collectMessages(filePath, messages) {
  const sourceText = fs.readFileSync(filePath, "utf8");
  const sourceFile = ts.createSourceFile(
    filePath,
    sourceText,
    ts.ScriptTarget.Latest,
    true,
    filePath.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );

  function visit(node) {
    if (ts.isCallExpression(node)) {
      const callName = ts.isIdentifier(node.expression)
        ? node.expression.text
        : null;
      if (callName === "defineMessage") {
        const id = readStringLiteral(node.arguments[0]);
        const defaultMessage = readStringLiteral(node.arguments[1]);
        const location = sourceFile.getLineAndCharacterOfPosition(
          node.getStart(sourceFile),
        );
        const ref = `${path.relative(root, filePath)}:${location.line + 1}`;
        if (!id || !defaultMessage) {
          throw new Error(
            `${ref} defineMessage() requires literal id and message`,
          );
        }
        if (!idPattern.test(id)) {
          throw new Error(`${ref} has invalid message id "${id}"`);
        }
        const existing = messages.get(id);
        if (existing && existing.defaultMessage !== defaultMessage) {
          throw new Error(
            `${ref} redefines "${id}" with a different default message`,
          );
        }
        messages.set(id, { defaultMessage, ref });
      } else if (
        callName === "defineText" ||
        callName === "defineSourceText" ||
        callName === "i18nT" ||
        callName === "i18nRich"
      ) {
        const defaultMessage = readStringLiteral(node.arguments[0]);
        if (!defaultMessage) return ts.forEachChild(node, visit);
        const location = sourceFile.getLineAndCharacterOfPosition(
          node.getStart(sourceFile),
        );
        const ref = `${path.relative(root, filePath)}:${location.line + 1}`;
        messages.set(defaultMessage, { defaultMessage, ref });
      }
    }
    ts.forEachChild(node, visit);
  }

  visit(sourceFile);
}

const messages = new Map();
for (const filePath of walk(srcDir)) {
  collectMessages(filePath, messages);
}

const backendRoot = path.resolve(root, "..", "backend");
const backendExtractor = path.join(root, "scripts", "extract-backend-i18n.py");
const backendResult = spawnSync("python3", [backendExtractor, backendRoot], {
  encoding: "utf8",
});
if (backendResult.status !== 0) {
  throw new Error(
    `Backend i18n extraction failed: ${backendResult.stderr || "unknown error"}`,
  );
}
for (const defaultMessage of JSON.parse(backendResult.stdout)) {
  messages.set(defaultMessage, {
    defaultMessage,
    ref: "backend HTTPException detail",
  });
}

// Every catalog key is rendered through IntlMessageFormat, so an invalid ICU
// message (for example i18next-style "{{count}}") must fail extraction here
// instead of throwing at render time.
const invalidMessages = [];
for (const { defaultMessage, ref } of messages.values()) {
  try {
    new IntlMessageFormat(defaultMessage, "en");
  } catch (error) {
    invalidMessages.push(`${ref} ${error.message}: ${defaultMessage}`);
  }
}
if (invalidMessages.length > 0) {
  throw new Error(`Invalid ICU messages:\n${invalidMessages.join("\n")}`);
}

const nextCatalog = Object.fromEntries(
  [...messages.entries()]
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([id, message]) => [id, message.defaultMessage]),
);
const nextJson = `${JSON.stringify(nextCatalog, null, 2)}\n`;

if (checkOnly) {
  const currentJson = fs.existsSync(catalogPath)
    ? fs.readFileSync(catalogPath, "utf8")
    : "";
  if (currentJson !== nextJson) {
    console.error(
      "src/locales/en.json is out of date. Run `npm run i18n:extract`.",
    );
    process.exit(1);
  }
  console.log(`i18n catalog is current (${messages.size} messages).`);
} else {
  fs.mkdirSync(path.dirname(catalogPath), { recursive: true });
  fs.writeFileSync(catalogPath, nextJson);
  console.log(
    `Wrote ${path.relative(root, catalogPath)} (${messages.size} messages).`,
  );
}
