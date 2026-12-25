import { defineText } from "@/lib/i18n";
import type { ConnectorLogoSpec } from "./connectorLogoTypes";

/** Brand logos for workflow apps and public feeds, merged into `ConnectorLogo`. */
export const WORKFLOW_CONNECTOR_LOGOS: Record<string, ConnectorLogoSpec> = {
  docusign: {
    kind: "image",
    label: defineText("DocuSign"),
    src: "/connector-logos/docusign.svg",
  },
  dropbox_sign: {
    kind: "image",
    label: defineText("Dropbox Sign"),
    src: "/connector-logos/dropbox-sign.svg",
  },
  espn: {
    kind: "inline",
    viewBox: "0 0 32 32",
    label: defineText("ESPN"),
    paths: (
      <>
        <rect width="32" height="32" rx="5" fill="#CC0000" />
        <text
          x="16"
          y="20.5"
          textAnchor="middle"
          fontFamily="Arial Black, Arial, Helvetica, sans-serif"
          fontSize="10.5"
          fontStyle="italic"
          fontWeight="900"
          fill="#FFFFFF"
        >
          ESPN
        </text>
      </>
    ),
  },
  google_directory: {
    kind: "image",
    label: defineText("Google Workspace directory"),
    src: "/connector-logos/google-workspace.svg",
  },
  google_calendar: {
    kind: "image",
    label: defineText("Google Calendar"),
    src: "/connector-logos/google-calendar.svg",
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
