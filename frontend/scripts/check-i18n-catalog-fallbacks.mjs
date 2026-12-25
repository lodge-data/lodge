import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const localeDir = path.join(process.cwd(), "src", "locales");
const english = JSON.parse(
  fs.readFileSync(path.join(localeDir, "en.json"), "utf8"),
);
const supported = ["es", "fr", "pt-BR", "ru", "zh-CN", "zh-TW"];
const priority = new Set(["ru", "zh-CN", "zh-TW"]);
const requiredTranslations = new Set([
  "Clear section",
  "Member management is not available.",
  "Publication source not found",
  "Select section",
  "Your role cannot publish to the whole project",
  "Your role does not include permission to change membership and group access.",
  "session principal is inactive",
]);
const technicalMessages = new Set([
  "abcd efgh ijkl mnop",
  "Amazon S3",
  "arXiv",
  "CoinGecko",
  "CollegeBasketballData.com",
  "CollegeFootballData.com",
  "CSV",
  "Ctrl K",
  "GitHub",
  "Gmail",
  "Google Drive",
  "HTML",
  "JavaScript",
  "JSON",
  "Lodge",
  "Azure OpenAI",
  "MiniMax",
  "OAuth",
  "OneDrive",
  "OpenAI",
  "OpenAlex",
  "OpenRouter",
  "OpenSearch URL",
  "PDF",
  "PostgreSQL",
  "Python",
  "QuickBooks Online",
  "RDF/XML",
  "Reddit",
  "Resend",
  "SEC EDGAR",
  "Sentry DSN",
  "SQL",
  "TXT",
  "TypeScript",
  "UTC",
  "X-Custom-Token",
  "XLSX",
  "{value0} GB",
  "AI",
  "Amazon Cognito",
  "Amazon DynamoDB",
  "Amazon Redshift",
  "Asana",
  "Auth0",
  "Azure Cosmos DB for NoSQL",
  "Azure SQL Database",
  "Clerk",
  "Ctrl+Enter",
  "Databricks SQL",
  "DocuSign",
  "Dropbox Sign",
  "Epicor",
  "ERPNext",
  "ESPN",
  "Firebase Auth",
  "Google BigQuery",
  "HubSpot",
  "int",
  "Jira Cloud",
  "JWKS URL",
  "Meta Ads",
  "NetSuite",
  "OpenID Connect",
  "Oracle Fusion Cloud ERP",
  "Paperless Parts",
  "Quo",
  "Salesforce",
  "Salesloft",
  "SAP S/4HANA Cloud",
  "ServiceNow",
  "Snowflake",
  "Supabase",
  "team_id",
  "Twilio SMS",
  "WhatsApp Business",
  "Wix Stores",
  "Workday",
  "ZoomInfo",
]);
const technicalWords = new Set([
  "app",
  "bucket",
  "caption",
  "cls",
  "datatable",
  "deg",
  "first",
  "http",
  "idp",
  "irb",
  "kind",
  "last",
  "middot",
  "name",
  "purpose",
  "rdf",
  "run",
  "saved",
  "source",
  "status",
  "time",
  "transform",
  "uuid",
  "value",
  "vid",
  "vs",
  "xml",
]);

function intentionalVerbatim(message) {
  if (technicalMessages.has(message)) return true;
  if (
    /^(?:https?:\/\/|chrome:\/\/|s3 · |~\/|[\w.+-]+@[\w.-]+|[\w-]+(?:\.[\w-]+){2,}|deployment\.)/.test(
      message,
    )
  )
    return true;
  let visible = message
    .replace(/<[^>]+>/g, " ")
    .replace(/\{[A-Za-z][A-Za-z0-9_]*\}/g, " ")
    .replace(/&[A-Za-z]+;/g, " ");
  const words = visible.match(/[A-Za-z]{2,}/g) ?? [];
  return words.every((word) => technicalWords.has(word.toLowerCase()));
}

const findings = [];
for (const locale of supported) {
  const catalog = JSON.parse(
    fs.readFileSync(path.join(localeDir, `${locale}.json`), "utf8"),
  );
  for (const message of requiredTranslations) {
    if (catalog[message] === english[message]) {
      findings.push(`${locale}: untranslated required message: ${message}`);
    }
  }
  if (!priority.has(locale)) continue;
  for (const [message, source] of Object.entries(english)) {
    if (catalog[message] !== source || intentionalVerbatim(message)) continue;
    findings.push(`${locale}: unexpected English fallback: ${message}`);
  }
}

if (findings.length) {
  console.error("Unexpected source-equal locale messages:");
  for (const finding of findings) console.error(`- ${finding}`);
  process.exit(1);
}
console.log(
  "Priority locale catalogs contain no unexpected English fallbacks.",
);
