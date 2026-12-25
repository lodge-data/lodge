import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import ts from "typescript";

const root = process.cwd();
const baselinePath = path.join(root, "scripts", "i18n-coverage-baseline.json");
const srcIndex = process.argv.indexOf("--src");
const srcDir = srcIndex >= 0 && process.argv[srcIndex + 1]
  ? path.resolve(root, process.argv[srcIndex + 1])
  : path.join(root, "src");
const ignoredFile = /(?:^|\/)__tests__(?:\/|$)|\.(?:spec|test|stories)\.[jt]sx?$/;
const letters = /\p{L}/u;
const visibleAttributes = new Set([
  "alt", "aria-description", "aria-label", "placeholder", "title",
]);
const visibleProperties = new Set([
  "actionDescription", "actionLabel", "ariaLabel", "body", "cancelLabel",
  "caption", "confirmDescription", "confirmLabel", "defaultName",
  "description", "detail", "display_name", "displayName", "emptyLabel",
  "emptyMessage", "error", "errorMessage", "fallback", "header", "heading",
  "headline", "help", "hint", "label", "loadingLabel", "locatorLabel",
  "message", "nameLabel", "newButtonLabel", "note", "noun", "placeholder",
  "pluralLabel", "purpose", "reason", "scope", "searchPlaceholder", "shapeLabel",
  "short", "singular", "statusLabel", "subtitle", "summary", "text", "title",
  "tooltip", "warning",
]);
const machineTokens = new Set([
  "__none__", "__unowned__", "AbortError", "ai_not_configured", "LineString", "MultiLineString",
  "MultiPolygon", "Polygon", "X", "Y", "Z", "(v)", "{...row}",
  "{ slot_name: [{...row}] }", "{column_name}", "{{input}}", "active", "amber", "archive",
  "attached", "attention", "auto_merge", "cannot_link", "datatable", "document",
  "document_workspace", "done", "draft", "en", "execute", "expired", "failed", "funded_by",
  "d", "disabled", "field_name", "idle", "internal", "kind", "manual", "mapping",
  "network binary graph projection is being prepared", "not_configured",
  "not_permitted", "operates_on", "outside partial run scope", "parameter",
  "pending", "recorded", "rejected", "required", "research_funder", "retrying",
  "review_total", "running", "saved",
  "s", "slate", "spreadsheet_workspace", "string", "target_property", "unreachable",
  // External trigger signing contract: the receiver matches these bytes.
  "timestamp.event-id.raw-body", "X-Lodge-Signature: v1=<hex>", "X-Lodge-Timestamp",
  "X-Lodge-Event-Id",
]);
const displayFunction = /(?:Label|Message|Summary|Description|Title|Text|Error|Reason|Headline|Caption|Tooltip|Humanize|Format|Display|Empty|Warning|Verb|Copy)$/i;
const nonDisplayFunction = /^(?:statusClass|statusTone|statusColor|statusHealth|statusSortValue|normalizeStatus|sourceText|formatDate|formatTime|formatWhen|formatMonth|formatAtUnit|formatDateTime|formatPercent|formatNumber|formatCompactNumber)$/;
const displayVariable = /(?:LABELS?|MESSAGES?|COPY|DESCRIPTIONS?|SUMMAR(?:Y|IES)|TITLES?|TOOLTIPS?|PLACEHOLDERS?|HEADLINES?|CAPTIONS?|TEXTS?|NOUNS?|VERBS?|WARNINGS?|ERRORS?|REASONS?|HEADINGS?|DETAILS?|NOTES?|PURPOSES?|FALLBACKS?|DEFAULTNAMES?|STATUS(?:TEXT|LABEL|MESSAGE)?|HELP|HINTS?)$/i;
const displayAttribute = /(?:Label|Message|Title|Description|Placeholder|Tooltip|Hint|Help|Headline|Caption|Summary|Text)$/;
const localizationCalls = new Set([
  "defineMessage", "defineMessages", "defineSourceText", "defineText", "i18nT",
  "i18nRich", "sourceText", "t", "translate",
]);

function walk(directory) {
  const files = [];
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const file = path.join(directory, entry.name);
    if (entry.isDirectory()) files.push(...walk(file));
    else if (/\.[jt]sx?$/.test(entry.name) && !ignoredFile.test(file)) files.push(file);
  }
  return files;
}

function normalize(value) {
  return value.replace(/\s+/g, " ").trim();
}

function machineData(value) {
  try {
    const parsed = JSON.parse(value);
    return parsed !== null && typeof parsed === "object";
  } catch {
    return false;
  }
}

function styleClasses(value) {
  const tokens = value.trim().split(/\s+/);
  return (tokens.length > 1 || /[-:[\]]/.test(value)) && tokens.every((token) =>
    /^(?:(?:dark|hover|focus|focus-visible|disabled|group-hover|sm|md|lg|xl):)*(?:(?:block|contents|flex|grid|hidden|inline|relative|absolute|fixed|sticky|truncate|uppercase|lowercase|capitalize|italic|not-italic)|(?:-?(?:bg|text|border|ring|shadow|rounded|p|px|py|pt|pr|pb|pl|m|mx|my|mt|mr|mb|ml|w|h|min-w|min-h|max-w|max-h|flex|grid|items|justify|gap|font|leading|tracking|opacity|cursor|transition|animate|overflow|whitespace|z|inset|top|right|bottom|left|col|row)-|\[))/.test(token),
  );
}

function technicalLiteral(value) {
  return styleClasses(value) ||
    /^(?:https?:\/\/|\/)[^\s]+$/.test(value) ||
    /^[a-z0-9_.-]+(?:\/[A-Za-z0-9_.*-]+)*\/[A-Za-z0-9_.*-]+\.[A-Za-z0-9_-]+$/.test(value) ||
    /^(?:GET|POST|PUT|PATCH|DELETE) \/\S+$/.test(value) ||
    /^python -m [A-Za-z0-9_.-]+(?: [A-Za-z0-9_.-]+)*$/.test(value);
}

function literal(node) {
  return ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)
    ? normalize(node.text)
    : null;
}

function staticTemplate(node) {
  return ts.isTemplateExpression(node)
    ? normalize(`${node.head.text}${node.templateSpans.map((span) => span.literal.text).join("")}`)
    : null;
}

function nameOf(node) {
  return ts.isIdentifier(node) || ts.isStringLiteral(node) ? node.text : null;
}

function customTag(owner) {
  return ts.isIdentifier(owner.tagName) && /^\p{Lu}/u.test(owner.tagName.text);
}

// Native elements show text only through the attributes above (and label on
// option, optgroup and track); object-property names such as scope or summary
// are display text only when a component receives them as props.
const nativeVisibleAttributes = new Set(["label"]);

function visibleAttribute(node) {
  const name = node.name.text;
  if (visibleAttributes.has(name) || displayAttribute.test(name)) return true;
  const owner = node.parent.parent;
  const component = (ts.isJsxOpeningElement(owner) || ts.isJsxSelfClosingElement(owner)) && customTag(owner);
  if (visibleProperties.has(name)) return component || nativeVisibleAttributes.has(name);
  return name === "value" && component;
}

function inFunction(node) {
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isFunctionLike(current)) return true;
  }
  return false;
}

function inTemplate(node) {
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isTemplateExpression(current)) return true;
    if (ts.isJsxExpression(current) || ts.isFunctionLike(current)) return false;
  }
  return false;
}

function visibleProperty(node) {
  let child = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isTypeNode(current) || ts.isCallExpression(current) || ts.isArrayLiteralExpression(current)) return null;
    if (ts.isPropertyAssignment(current)) return visibleProperties.has(nameOf(current.name) ?? "") ? current : null;
    if (ts.isConditionalExpression(current) && child === current.condition) return null;
    if (ts.isFunctionLike(current) || ts.isJsxAttribute(current) || ts.isJsxElement(current) || ts.isJsxSelfClosingElement(current)) return null;
    child = current;
  }
  return null;
}

function visibleJsxExpression(node) {
  let child = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isPropertyAssignment(current) || ts.isArrayLiteralExpression(current) || ts.isCallExpression(current)) return null;
    if (ts.isConditionalExpression(current) && child === current.condition) return null;
    if (ts.isBinaryExpression(current) && child === current.left && [ts.SyntaxKind.AmpersandAmpersandToken, ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken].includes(current.operatorToken.kind)) return null;
    if (ts.isJsxExpression(current)) return ts.isJsxAttribute(current.parent) ? (visibleAttribute(current.parent) ? current : null) : current;
    if (ts.isJsxAttribute(current) || ts.isFunctionLike(current)) return null;
    child = current;
  }
  return null;
}

function functionName(node) {
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isFunctionDeclaration(current) && current.name) return current.name.text;
    if ((ts.isArrowFunction(current) || ts.isFunctionExpression(current)) && ts.isVariableDeclaration(current.parent) && ts.isIdentifier(current.parent.name)) return current.parent.name.text;
    if (ts.isMethodDeclaration(current) && ts.isIdentifier(current.name)) return current.name.text;
  }
  return null;
}

function returnedDisplayValue(node) {
  const functionLabel = functionName(node);
  if (!functionLabel || !displayFunction.test(functionLabel) || nonDisplayFunction.test(functionLabel)) return false;
  let child = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isCallExpression(current) || ts.isNewExpression(current) || ts.isPropertyAssignment(current) || ts.isObjectLiteralExpression(current) || ts.isJsxElement(current) || ts.isJsxSelfClosingElement(current) || ts.isJsxFragment(current)) return false;
    if (ts.isConditionalExpression(current) && child === current.condition) return false;
    if (ts.isBinaryExpression(current) && ![ts.SyntaxKind.PlusToken, ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken].includes(current.operatorToken.kind)) return false;
    if (ts.isReturnStatement(current)) return true;
    if (ts.isFunctionLike(current)) return false;
    child = current;
  }
  return false;
}

function displayVariableName(node) {
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isBindingElement(current) && ts.isIdentifier(current.name) && displayVariable.test(current.name.text)) return current.name.text;
    if (ts.isCallExpression(current) || ts.isFunctionLike(current)) return null;
    if (ts.isVariableDeclaration(current) && ts.isIdentifier(current.name) && displayVariable.test(current.name.text)) return current.name.text;
  }
  return null;
}

function isVariableValue(node, declarationName) {
  let child = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isTypeNode(current)) return false;
    if ((ts.isPropertyAssignment(current) || ts.isMethodDeclaration(current) || ts.isPropertyDeclaration(current)) && child === current.name) return false;
    if (ts.isCallExpression(current) || ts.isNewExpression(current) || ts.isJsxElement(current) || ts.isJsxSelfClosingElement(current) || ts.isJsxFragment(current)) return false;
    if (ts.isConditionalExpression(current) && child === current.condition) return false;
    if (ts.isBinaryExpression(current) && ![ts.SyntaxKind.PlusToken, ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken].includes(current.operatorToken.kind)) return false;
    if (ts.isBindingElement(current) && ts.isIdentifier(current.name)) return current.name.text === declarationName;
    if (ts.isVariableDeclaration(current) && ts.isIdentifier(current.name)) return current.name.text === declarationName;
    if (ts.isFunctionLike(current)) return false;
    child = current;
  }
  return false;
}

function displayAssignment(node) {
  let child = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isCallExpression(current) || ts.isNewExpression(current)) return null;
    if (ts.isConditionalExpression(current) && child === current.condition) return null;
    if (ts.isBinaryExpression(current) && current.operatorToken.kind === ts.SyntaxKind.EqualsToken && child === current.right && ts.isIdentifier(current.left) && displayVariable.test(current.left.text)) return current.left.text;
    if (ts.isBinaryExpression(current) && ![ts.SyntaxKind.PlusToken, ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken].includes(current.operatorToken.kind)) return null;
    if (ts.isFunctionLike(current)) return null;
    child = current;
  }
  return null;
}

function displayArray(node) {
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isCallExpression(current) || ts.isFunctionLike(current)) return null;
    if (!ts.isArrayLiteralExpression(current)) continue;
    const index = current.elements.findIndex((element) => element === node);
    if (index > 0 && ts.isArrayLiteralExpression(current.parent) && !ts.isArrayLiteralExpression(current.parent.parent) && (/\s/.test(node.text) || /^\p{Lu}/u.test(node.text))) return current;
    const declaration = current.parent;
    return ts.isVariableDeclaration(declaration) && index >= 0 && ts.isIdentifier(declaration.name) && /(?:COPY|DISPLAY|LABELS|OPTIONS|WEEKDAYS|SECTIONS|CATEGORIES)/.test(declaration.name.text) && (/\s/.test(node.text) || /^\p{Lu}/u.test(node.text)) ? current : null;
  }
  return null;
}

function visibleCall(node) {
  let child = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isConditionalExpression(current) && child === current.condition) return null;
    if (ts.isCallExpression(current)) {
      if (ts.isIdentifier(current.expression) && /^set[A-Za-z0-9]*(?:Error|Warning|Message|Detail|Headline|Title|Text)$/.test(current.expression.text)) return current.arguments[0] === child ? current : null;
      if (!ts.isPropertyAccessExpression(current.expression) || !ts.isIdentifier(current.expression.expression)) return null;
      const owner = current.expression.expression.text;
      const method = current.expression.name.text;
      const visible = owner === "toast" ? ["error", "info", "message", "success", "warning"] : owner === "window" ? ["alert", "confirm", "prompt"] : [];
      return visible.includes(method) && current.arguments[0] === child ? current : null;
    }
    if (ts.isFunctionLike(current) || ts.isJsxElement(current) || ts.isJsxSelfClosingElement(current)) return null;
    child = current;
  }
  return null;
}

function errorConstruction(node) {
  let child = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isNewExpression(current) && ts.isIdentifier(current.expression) && ["Error", "TypeError", "RangeError"].includes(current.expression.text)) return current.arguments?.[0] === child ? current : null;
    if (ts.isCallExpression(current) || ts.isFunctionLike(current)) return null;
    child = current;
  }
  return null;
}

function insideLocalization(node) {
  for (let current = node.parent; current; current = current.parent) {
    if (ts.isCallExpression(current) && ts.isIdentifier(current.expression) && localizationCalls.has(current.expression.text)) return true;
    if (ts.isJsxElement(current) || ts.isJsxSelfClosingElement(current)) break;
  }
  return false;
}

function embeddedMessageValue(node) {
  let child = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (ts.isFunctionLike(current) || ts.isTypeNode(current)) return null;
    if ((ts.isPropertyAssignment(current) || ts.isMethodDeclaration(current) || ts.isPropertyDeclaration(current)) && child === current.name) return null;
    if (ts.isConditionalExpression(current) && child === current.condition) return null;
    if (ts.isBinaryExpression(current) && ![ts.SyntaxKind.PlusToken, ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken].includes(current.operatorToken.kind)) return null;
    if (ts.isCallExpression(current) && ts.isIdentifier(current.expression) && ["defineSourceText", "i18nT", "i18nRich"].includes(current.expression.text)) {
      const index = current.arguments.findIndex((argument) => argument === child || (argument.pos <= node.pos && node.end <= argument.end));
      return index > 0 ? current : null;
    }
    child = current;
  }
  return null;
}

function classify(node) {
  if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && localizationCalls.has(node.expression.text)) {
    const message = node.arguments[0] && literal(node.arguments[0]);
    if (message && technicalLiteral(message)) return { kind: "translated-machine-content", text: message };
  }
  if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === "defineSourceText" && !inFunction(node)) return { kind: "module-source-translation", text: "defineSourceText executes before locale changes; use defineText metadata" };
  if (ts.isJsxText(node)) {
    if (ts.isJsxElement(node.parent) && ts.isIdentifier(node.parent.openingElement.tagName) && node.parent.openingElement.tagName.text === "text") return null;
    const text = normalize(node.text);
    return letters.test(text) && !machineData(text) && !technicalLiteral(text) ? { kind: "jsx-text", text } : null;
  }
  if (ts.isJsxAttribute(node) && visibleAttribute(node)) {
    const text = node.initializer && literal(node.initializer);
    return text && letters.test(text) && !machineData(text) && !machineTokens.has(text) && !technicalLiteral(text) ? { kind: `attribute:${node.name.text}`, text } : null;
  }
  if (!ts.isStringLiteral(node) && !ts.isNoSubstitutionTemplateLiteral(node) && !ts.isTemplateExpression(node)) return null;
  const text = normalize(node.getText().replace(/^[\'"`]|[\'"`]$/g, ""));
  if (!letters.test(text) || machineData(text) || technicalLiteral(text)) return null;
  const embedded = ts.isTemplateExpression(node) ? staticTemplate(node) : text;
  if (embedded && letters.test(embedded) && !machineTokens.has(embedded) && embeddedMessageValue(node)) return { kind: "embedded-message-value", text: embedded };
  if (literal(node) && !machineTokens.has(text) && displayArray(node)) return { kind: "display-array", text };
  if (visibleJsxExpression(node)) {
    if (machineTokens.has(text)) return null;
    if (ts.isTemplateExpression(node) && !letters.test(staticTemplate(node) ?? "")) return null;
    return { kind: "jsx-expression", text };
  }
  const property = visibleProperty(node);
  if (property) return machineTokens.has(text) ? null : { kind: `property:${nameOf(property.name)}`, text };
  if (visibleCall(node)) return { kind: "imperative-message", text };
  if (errorConstruction(node)) return { kind: "error-message", text };
  const variable = displayVariableName(node);
  if (variable && !machineTokens.has(text) && !inTemplate(node) && (!ts.isTemplateExpression(node) || letters.test(staticTemplate(node) ?? "")) && isVariableValue(node, variable)) return { kind: `variable-copy:${variable}`, text };
  const assignment = displayAssignment(node);
  if (assignment && !machineTokens.has(text) && !inTemplate(node) && (!ts.isTemplateExpression(node) || letters.test(staticTemplate(node) ?? ""))) return { kind: `assignment-copy:${assignment}`, text };
  if (!machineTokens.has(text) && !inTemplate(node) && (!ts.isTemplateExpression(node) || (letters.test(staticTemplate(node) ?? "") && staticTemplate(node) !== "v")) && returnedDisplayValue(node)) return { kind: "function-output", text };
  return null;
}

const findings = [];
for (const file of walk(srcDir)) {
  const source = fs.readFileSync(file, "utf8");
  const sourceFile = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  function visit(node) {
    const finding = classify(node);
    if (finding && (["embedded-message-value", "translated-machine-content"].includes(finding.kind) || !insideLocalization(node))) {
      const location = sourceFile.getLineAndCharacterOfPosition(node.getStart(sourceFile));
      findings.push({ file: path.relative(root, file), line: location.line + 1, column: location.character + 1, ...finding });
    }
    ts.forEachChild(node, visit);
  }
  visit(sourceFile);
}

function stableFinding({ file, kind, text }) {
  return { file, kind, text };
}

function findingKey(finding) {
  return JSON.stringify(stableFinding(finding));
}

function sortedStableFindings(values) {
  return values
    .map(stableFinding)
    .sort((left, right) => findingKey(left).localeCompare(findingKey(right)));
}

if (process.argv.includes("--record")) {
  fs.writeFileSync(baselinePath, `${JSON.stringify({ findings: sortedStableFindings(findings) }, null, 2)}\n`);
  console.log(`Recorded ${findings.length} known i18n coverage finding(s).`);
  process.exit(0);
}

if (process.argv.includes("--check")) {
  const baseline = fs.existsSync(baselinePath)
    ? JSON.parse(fs.readFileSync(baselinePath, "utf8"))
    : { findings: [] };
  const known = new Set((baseline.findings ?? []).map(findingKey));
  const current = new Set(findings.map(findingKey));
  const added = findings.filter((finding) => !known.has(findingKey(finding)));
  const fixed = (baseline.findings ?? []).filter((finding) => !current.has(findingKey(finding)));
  console.log(JSON.stringify({
    findingCount: findings.length,
    knownFindingCount: findings.length - added.length,
    newFindingCount: added.length,
    fixedFindingCount: fixed.length,
    findings: added,
  }, null, 2));
  if (fixed.length > 0) {
    console.log(`FIXED ${fixed.length} baseline finding(s); run with --record to remove them.`);
  }
  if (added.length > 0) process.exit(1);
} else {
  console.log(JSON.stringify({ findingCount: findings.length, fileCount: new Set(findings.map(({ file }) => file)).size, findings }, null, 2));
}
