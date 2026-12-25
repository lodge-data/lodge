/**
 * Brand logos for registered connector types. Keys here mirror the
 * backend `SourceRegistry` — when a new source is registered, add a
 * matching entry below. A type without a bundled brand mark uses
 * `kind: "plug"`, the generic plug icon that unknown types also get.
 *
 * Colors are hardcoded per brand (trademark guidelines prohibit tinting).
 */

import { IconPlug } from "@tabler/icons-react";
import { CORE_CONNECTOR_LOGOS } from "./connectorCoreLogos";
import { WORKFLOW_CONNECTOR_LOGOS } from "./connectorWorkflowLogos";
import type { ConnectorLogoSpec } from "./connectorLogoTypes";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";

interface ConnectorLogoProps {
  connectorType: string;
  size?: number;
  className?: string;
}

const LOGOS: Record<string, ConnectorLogoSpec> = {
  ...CORE_CONNECTOR_LOGOS,
  ...WORKFLOW_CONNECTOR_LOGOS,
  coingecko: {
    kind: "image",
    label: defineText("CoinGecko"),
    src: "/connector-logos/coingecko.svg",
  },
  clinicaltrials_gov: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("ClinicalTrials.gov"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#2563EB" />
        <path d="M9 8h14v16H9z" fill="#FFFFFF" />
        <path
          d="M16 11v10M11 16h10"
          stroke="#2563EB"
          strokeWidth="2.2"
          strokeLinecap="round"
        />
        <path
          d="M12 24h8"
          stroke="#BFDBFE"
          strokeWidth="2"
          strokeLinecap="round"
        />
      </>
    ),
  },
  college_football_data: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("CollegeFootballData.com"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0B5D3B" />
        <path
          d="M10 8h12c1.7 1.5 2.7 4.2 2.7 8s-1 6.5-2.7 8H10c-1.7-1.5-2.7-4.2-2.7-8S8.3 9.5 10 8z"
          fill="#8B4A20"
        />
        <path
          d="M16 9.5v13M13.5 13h5M13.5 16h5M13.5 19h5"
          stroke="#fff"
          strokeWidth="1.25"
          strokeLinecap="round"
        />
      </>
    ),
  },
  college_basketball_data: {
    kind: "image",
    label: defineText("CollegeBasketballData.com"),
    src: "/connector-logos/college-basketball-data.ico",
  },
  courtlistener_recap: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("CourtListener RECAP"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#1F2937" />
        <path d="M8 9h16v14H8z" fill="#FFFFFF" />
        <path
          d="M10 12h12M10 15h12M10 18h8"
          stroke="#1F2937"
          strokeWidth="1.4"
        />
        <path d="M7 9l9-5 9 5" fill="none" stroke="#F59E0B" strokeWidth="2" />
        <path
          d="M12 23h8"
          stroke="#F59E0B"
          strokeWidth="2"
          strokeLinecap="round"
        />
      </>
    ),
  },
  firecrawl: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Firecrawl"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0F1115" />
        <path
          d="M16 6c-2 4-6 5-6 11a6 6 0 0 0 12 0c0-3-2-5-3-7-1 2-2 3-3 3 0-3 1-5 0-7z"
          fill="#F26522"
        />
        <circle cx="16" cy="19" r="2" fill="#FFD66B" />
      </>
    ),
  },
  google_drive: {
    kind: "image",
    label: defineText("Google Drive"),
    src: "/connector-logos/googledrive.svg",
  },
  icloud_contacts: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("iCloud Contacts"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0A84FF" />
        <path
          d="M9.8 19.8h12.4a4.4 4.4 0 0 0 .8-8.7 6 6 0 0 0-11.2-1.8 5.3 5.3 0 0 0-2 10.5z"
          fill="#FFFFFF"
        />
        <circle cx="16" cy="17" r="2.4" fill="#0A84FF" />
        <path
          d="M11.8 23.6c.8-2 2.3-3 4.2-3s3.4 1 4.2 3"
          fill="none"
          stroke="#0A84FF"
          strokeWidth="1.6"
          strokeLinecap="round"
        />
      </>
    ),
  },
  onedrive: {
    kind: "image",
    label: defineText("OneDrive"),
    src: "/connector-logos/onedrive.svg",
  },
  fred: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("FRED (St. Louis Fed)"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#003C71" />
        <path
          d="M6 21h20"
          stroke="#FFFFFF"
          strokeWidth="1.5"
          strokeLinecap="round"
        />
        <path
          d="M6.5 17l4-3 3 1.5 4-6 4 2 5-5"
          fill="none"
          stroke="#7DD3FC"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="22" cy="9.5" r="1.5" fill="#FFFFFF" />
      </>
    ),
  },
  gdelt: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("GDELT"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#1B3A57" />
        <circle
          cx="16"
          cy="16"
          r="8"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="1.6"
        />
        <path
          d="M8 16h16M16 8c2.4 2.2 3.6 5 3.6 8s-1.2 5.8-3.6 8c-2.4-2.2-3.6-5-3.6-8s1.2-5.8 3.6-8z"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="1.4"
        />
        <circle cx="22" cy="11" r="1.6" fill="#FFD66B" />
      </>
    ),
  },
  github: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("GitHub"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#181717" />
        <path
          d="M16 6.5c-5.2 0-9.5 4.3-9.5 9.5 0 4.2 2.7 7.8 6.5 9 .5.1.7-.2.7-.5v-1.7c-2.7.6-3.2-1.3-3.2-1.3-.4-1.1-1.1-1.4-1.1-1.4-.9-.6.1-.6.1-.6 1 .1 1.5 1 1.5 1 .9 1.5 2.3 1.1 2.9.8.1-.6.4-1.1.6-1.3-2.1-.2-4.3-1.1-4.3-4.7 0-1 .4-1.9 1-2.5-.1-.3-.4-1.3.1-2.7 0 0 .8-.3 2.7 1 .8-.2 1.6-.3 2.5-.3s1.7.1 2.5.3c1.9-1.3 2.7-1 2.7-1 .5 1.4.2 2.4.1 2.7.6.7 1 1.5 1 2.5 0 3.6-2.2 4.4-4.3 4.7.3.3.6.9.6 1.7v2.6c0 .3.2.6.7.5 3.8-1.3 6.5-4.9 6.5-9 0-5.2-4.3-9.5-9.5-9.5z"
          fill="#FFFFFF"
        />
      </>
    ),
  },
  gmail: {
    kind: "image",
    label: defineText("Gmail"),
    src: "/connector-logos/gmail.svg",
  },
  hackernews: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Hacker News"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#FF6600" />
        <path d="M8 6.5h3l5 9 5-9h3l-6.5 11v8.5h-3v-8.5z" fill="#FFFFFF" />
      </>
    ),
  },
  hyperliquid_market_data: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Hyperliquid Market Data"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0B1220" />
        <path
          d="M8 20l5-8 4 5 6-9"
          fill="none"
          stroke="#2DD4BF"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M8 24h16"
          stroke="#94A3B8"
          strokeWidth="1.6"
          strokeLinecap="round"
        />
      </>
    ),
  },
  notion: {
    kind: "image",
    label: defineText("Notion"),
    src: "/connector-logos/notion.svg",
  },
  nws: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("National Weather Service"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#174A7E" />
        <path d="M6 22h20M7 16h18" stroke="#FFFFFF" strokeWidth="1.5" />
        <path d="M10 12h12l-6 12z" fill="#F5C542" />
      </>
    ),
  },
  lodge_project_assets: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Lodge Project Assets"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#111827" />
        <path d="M8 9h16v5H8zM8 18h7v5H8zM18 18h6v5h-6z" fill="#E5E7EB" />
        <path d="M10 11h8M10 20h3M20 20h2" stroke="#111827" strokeWidth="1.3" />
      </>
    ),
  },
  lodge_project_operations: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Lodge Project Operations"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#1F2937" />
        <circle
          cx="16"
          cy="16"
          r="7"
          fill="none"
          stroke="#F9FAFB"
          strokeWidth="2"
        />
        <path
          d="M16 10v6l4 3"
          fill="none"
          stroke="#60A5FA"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  s3: {
    kind: "image",
    label: defineText("Amazon S3"),
    src: "/connector-logos/amazon-s3.svg",
  },
  sec_edgar: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("SEC EDGAR"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0B3D91" />
        <rect x="7" y="11" width="18" height="13" rx="1" fill="#FFFFFF" />
        <rect x="9" y="13.5" width="14" height="1.4" fill="#0B3D91" />
        <rect x="9" y="16.5" width="14" height="1.4" fill="#0B3D91" />
        <rect x="9" y="19.5" width="10" height="1.4" fill="#0B3D91" />
        <path
          d="M7 11l9-5 9 5"
          fill="none"
          stroke="#FFD66B"
          strokeWidth="2"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  sysml_v2: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("SysML v2 Model"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#1E3A5F" />
        <rect x="6" y="6" width="9" height="7" rx="1" fill="#E2E8F0" />
        <rect x="17" y="19" width="9" height="7" rx="1" fill="#E2E8F0" />
        <rect x="6" y="19" width="9" height="7" rx="1" fill="#94A3B8" />
        <path
          d="M10.5 13v6M15 22.5h2M21.5 19v-3h-11"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  usgs_earthquakes: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("USGS Earthquakes"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0F766E" />
        <path
          d="M6 21h20"
          stroke="#D1FAE5"
          strokeWidth="2"
          strokeLinecap="round"
        />
        <path
          d="M7 18h3l2-5 3 10 3-14 3 9h4"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  wikidata: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Wikidata"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#0E101A" />
        <path
          d="M5.5 9.5h2v13h-2zM8.5 9.5h2v13h-2zM12.5 9.5h2v13h-2zM15.5 9.5h2v13h-2zM19.5 9.5h2v13h-2zM23.5 9.5h2v13h-2z"
          fill="#9CA3AF"
        />
        <path d="M11 9.5h2v13h-2z" fill="#FFFFFF" />
        <path d="M18 9.5h2v13h-2z" fill="#FFFFFF" />
        <path d="M26 9.5h2v13h-2z" fill="#FFFFFF" />
      </>
    ),
  },
  yahoo_finance: {
    kind: "image",
    label: defineText("Yahoo Finance"),
    src: "/connector-logos/yahoo-finance.svg",
  },
  yahoo_finance_live_market_data: {
    kind: "image",
    label: defineText("Yahoo Finance Live Market Data"),
    src: "/connector-logos/yahoo-finance.svg",
  },
  postgres_readonly: {
    kind: "image",
    label: defineText("PostgreSQL"),
    src: "/connector-logos/postgresql.svg",
  },
  quickbooks: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("QuickBooks Online"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#2CA01C" />
        <circle cx="16" cy="16" r="9" fill="none" stroke="#FFFFFF" strokeWidth="2" />
        <path d="M11 16h7m-7 0a3 3 0 1 1 0-6m10 6h-7m7 0a3 3 0 1 0 0 6" fill="none" stroke="#FFFFFF" strokeWidth="2" strokeLinecap="round" />
      </>
    ),
  },
  twilio: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Twilio SMS"),
    paths: (
      <>
        <circle cx="16" cy="16" r="13" fill="none" stroke="#F22F46" strokeWidth="3.5" />
        <circle cx="12.2" cy="12.2" r="2.6" fill="#F22F46" />
        <circle cx="19.8" cy="12.2" r="2.6" fill="#F22F46" />
        <circle cx="12.2" cy="19.8" r="2.6" fill="#F22F46" />
        <circle cx="19.8" cy="19.8" r="2.6" fill="#F22F46" />
      </>
    ),
  },
  whatsapp: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("WhatsApp Business"),
    paths: (
      <>
        <rect width="32" height="32" rx="7" fill="#25D366" />
        <path
          d="M16 7a9 9 0 0 0-7.8 13.5L7 25l4.6-1.2A9 9 0 1 0 16 7z"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="2"
          strokeLinejoin="round"
        />
      </>
    ),
  },
  lodge_sms: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Lodge texting"),
    paths: (
      <>
        <rect width="32" height="32" rx="7" fill="#1F2937" />
        <path
          d="M8 10.5A2.5 2.5 0 0 1 10.5 8h11A2.5 2.5 0 0 1 24 10.5v7a2.5 2.5 0 0 1-2.5 2.5H15l-4.5 4v-4h0A2.5 2.5 0 0 1 8 17.5Z"
          fill="#FFFFFF"
        />
        <circle cx="12.5" cy="14" r="1.3" fill="#1F2937" />
        <circle cx="16" cy="14" r="1.3" fill="#1F2937" />
        <circle cx="19.5" cy="14" r="1.3" fill="#1F2937" />
      </>
    ),
  },
  reddit: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("Reddit"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#FF4500" />
        <circle cx="16" cy="18" r="9" fill="#FFFFFF" />
        <circle cx="12.5" cy="17.5" r="1.4" fill="#FF4500" />
        <circle cx="19.5" cy="17.5" r="1.4" fill="#FF4500" />
        <path
          d="M12 21c1 1 2.4 1.5 4 1.5s3-0.5 4-1.5"
          fill="none"
          stroke="#FF4500"
          strokeWidth="1.4"
          strokeLinecap="round"
        />
        <circle cx="23.5" cy="9.5" r="1.5" fill="#FFFFFF" />
        <path d="M19 14l4-4" stroke="#FFFFFF" strokeWidth="1.2" />
      </>
    ),
  },
  rss_atom: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("RSS / Atom"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#F26522" />
        <circle cx="9.5" cy="22.5" r="2.5" fill="#FFFFFF" />
        <path
          d="M6.5 13.5a12 12 0 0 1 12 12"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="3"
          strokeLinecap="round"
        />
        <path
          d="M6.5 7.5a18 18 0 0 1 18 18"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth="3"
          strokeLinecap="round"
        />
      </>
    ),
  },
};

export function ConnectorLogo({
  connectorType,
  size = 16,
  className,
}: ConnectorLogoProps) {
  const { t: i18nT } = useI18n();
  const spec = LOGOS[connectorType];
  if (!spec || spec.kind === "plug") {
    return (
      <IconPlug
        size={size}
        className={className}
        // A fixed gray stays visible on the white logo tile in dark mode.
        color="#6B7280"
        aria-label={i18nT(spec ? spec.label : "connector")}
        role="img"
      />
    );
  }

  if (spec.kind === "image") {
    return (
      <img
        src={spec.src}
        width={size}
        height={size}
        className={className}
        alt={i18nT(spec.label)}
        decoding="async"
        draggable={false}
        style={{ display: "inline-block", objectFit: "contain" }}
      />
    );
  }

  return (
    <svg
      width={size}
      height={size}
      viewBox={spec.viewBox}
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      role="img"
      aria-label={i18nT(spec.label)}
    >
      {spec.paths}
    </svg>
  );
}
