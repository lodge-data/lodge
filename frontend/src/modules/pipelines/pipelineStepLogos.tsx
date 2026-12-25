/**
 * Custom logos for automation step (pipeline node) types, in the same
 * filled, small-size-legible visual language as the asset logos in
 * ``modules/workspace/runtimeLogos``. Asset-kind logos stay in that
 * collection; this file only holds glyphs for pipeline steps.
 */
import { createArtifactLogo } from "@/modules/workspace/runtimeLogos";

/** Ontology query: entity graph under a magnifier lens. */
export const OntologyQueryLogo = createArtifactLogo(() => (
  <>
    <path
      d="M7 7.5 12.5 4.75 18 7.5M7 7.5l1.1 5.4M18 7.5l-.7 3.3"
      stroke="#ddd6fe"
      strokeWidth="1.4"
      fill="none"
    />
    <circle cx="7" cy="7.5" r="2.4" fill="#7c3aed" />
    <circle cx="12.5" cy="4.75" r="2.2" fill="#a855f7" />
    <circle cx="18" cy="7.5" r="2.4" fill="#6d28d9" />
    <circle
      cx="13.9"
      cy="14.4"
      r="3.5"
      fill="#f5f3ff"
      stroke="#4c1d95"
      strokeWidth="1.45"
    />
    <path
      d="m16.5 17 3.2 3.2"
      stroke="#4c1d95"
      strokeWidth="1.7"
      strokeLinecap="round"
    />
  </>
));

/** Operation propose: document carrying a review seal. */
export const OperationProposeLogo = createArtifactLogo(() => (
  <>
    <path d="M5.5 3.75h9.25l3.75 3.75v12.75H5.5z" fill="#0ea5e9" />
    <path d="M14.75 3.75V7.5h3.75" fill="#7dd3fc" />
    <path
      d="M8.25 10h8M8.25 12.75h8M8.25 15.5h3.75"
      stroke="#f0f9ff"
      strokeWidth="1.3"
      strokeLinecap="round"
    />
    <circle cx="16.4" cy="16.6" r="3.85" fill="#e11d48" />
    <path
      d="m14.8 16.6 1.2 1.2 2.1-2.4"
      stroke="#fff1f2"
      strokeWidth="1.5"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </>
));

/** Operation execute: governed play inside a shield. */
export const OperationExecuteLogo = createArtifactLogo(() => (
  <>
    <path
      d="M12 2.9 19.4 5.7v6.3c0 4.2-2.9 7.4-7.4 9.1-4.5-1.7-7.4-4.9-7.4-9.1V5.7z"
      fill="#059669"
    />
    <path d="M9.9 8.5v7l6-3.5z" fill="#ecfdf5" />
  </>
));

/** Operation report: ledger card with checked rows. */
export const OperationReportLogo = createArtifactLogo(() => (
  <>
    <rect x="4.75" y="3.75" width="14.5" height="16.5" rx="2.5" fill="#4f46e5" />
    <path
      d="M11.4 8.1h5M11.4 12h5M11.4 15.9h5"
      stroke="#e0e7ff"
      strokeWidth="1.35"
      strokeLinecap="round"
    />
    <path
      d="m7.4 8.1.85.85 1.5-1.7M7.4 12l.85.85 1.5-1.7M7.4 15.9l.85.85 1.5-1.7"
      stroke="#a5b4fc"
      strokeWidth="1.3"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </>
));

/** Agent task: the Lodge agent head with antenna. */
export const AgentTaskLogo = createArtifactLogo(() => (
  <>
    <path d="M12 5.4v2.5" stroke="#b45309" strokeWidth="1.5" strokeLinecap="round" />
    <circle cx="12" cy="4.4" r="1.35" fill="#b45309" />
    <rect x="4.75" y="7.75" width="14.5" height="11" rx="3.4" fill="#f59e0b" />
    <circle cx="9.4" cy="12.4" r="1.5" fill="#fffbeb" />
    <circle cx="14.6" cy="12.4" r="1.5" fill="#fffbeb" />
    <path d="M9.6 15.6h4.8" stroke="#fde68a" strokeWidth="1.5" strokeLinecap="round" />
  </>
));

/** Function: governed code window. */
export const FunctionLogo = createArtifactLogo(() => (
  <>
    <rect x="4" y="4.25" width="16" height="15.5" rx="2.6" fill="#1e293b" />
    <path
      d="m10 9.25-2.75 2.75L10 14.75"
      stroke="#34d399"
      strokeWidth="1.7"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <path
      d="m14 9.25 2.75 2.75L14 14.75"
      stroke="#34d399"
      strokeWidth="1.7"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
    <path d="M8 17h8" stroke="#475569" strokeWidth="1.5" strokeLinecap="round" />
  </>
));

/** Notification: bell with an alert signal. */
export const NotificationLogo = createArtifactLogo(() => (
  <>
    <path
      d="M12 3.5a5.4 5.4 0 0 1 5.4 5.4c0 2.9.75 4.5 1.85 5.85H4.75C5.85 13.4 6.6 11.8 6.6 8.9A5.4 5.4 0 0 1 12 3.5Z"
      fill="#eab308"
    />
    <path d="M9.9 16.3a2.1 2.1 0 0 0 4.2 0z" fill="#a16207" />
    <circle cx="17.6" cy="5.9" r="2.5" fill="#ef4444" />
  </>
));

/** External webhook: eyed hook with a barbed tip. */
export const WebhookLogo = createArtifactLogo(() => (
  <>
    <path
      d="M9.5 7.9v5.3a4.15 4.15 0 0 0 8.3 0v-1.1"
      stroke="#65a30d"
      strokeWidth="2.1"
      fill="none"
      strokeLinecap="round"
    />
    <circle cx="9.5" cy="6.1" r="2.35" fill="#d9f99f" />
    <circle cx="9.5" cy="6.1" r="1.05" fill="#365314" />
    <path d="m16.1 12.9 1.7-3.5 1.7 3.5z" fill="#3f6212" />
  </>
));

/** DataTable materialization: table with a write-in badge. */
export const DataTableMaterializeLogo = createArtifactLogo(() => (
  <>
    <rect x="4" y="4.5" width="16" height="13" rx="2.5" fill="#0284c7" />
    <path d="M4 9h16M9 4.5v13M14.5 4.5v13" stroke="#e0f2fe" strokeWidth="1.3" />
    <circle cx="16.75" cy="16.5" r="4.35" fill="#075985" />
    <path
      d="M16.75 13.9v3.4m0 0 1.9-1.9m-1.9 1.9-1.9-1.9M14.9 19.1h3.7"
      stroke="#bae6fd"
      strokeWidth="1.4"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </>
));

/** Live stream analytics: pulse trace card. */
export const StreamAnalyticsLogo = createArtifactLogo(() => (
  <>
    <rect x="4" y="4.5" width="16" height="15" rx="3" fill="#e11d48" />
    <path
      d="M6.4 12h2.5l1.6-3.7 2.7 7.4 1.7-3.7h2.7"
      stroke="#fff1f2"
      strokeWidth="1.7"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </>
));

/** Quality check: award rosette with a check. */
export const QualityCheckLogo = createArtifactLogo(() => (
  <>
    <path d="m8.8 13.2-1.9 6.4 5.1-2.7 5.1 2.7-1.9-6.4" fill="#0f766e" />
    <circle cx="12" cy="9.4" r="5.7" fill="#14b8a6" />
    <path
      d="m9.5 9.4 1.8 1.8 3.3-3.6"
      stroke="#f0fdfa"
      strokeWidth="1.7"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </>
));
