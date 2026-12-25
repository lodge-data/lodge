/* eslint-disable react-refresh/only-export-components */
import { VideoLogo, VideoWorkspaceLogo } from "./videoLogos";
import { forwardRef } from "react";
import type { IconProps, TablerIcon } from "@tabler/icons-react";
import type {
  PublicationSourceType,
  WorkspaceKind,
} from "@/modules/publishing/api";
import type { AssetKind } from "./api";
import { createArtifactLogo } from "./createArtifactLogo";
import { useI18n } from "@/lib/i18n";

export { createArtifactLogo } from "./createArtifactLogo";

function documentSheetMark({
  fill,
  fold,
  line,
  shadow,
}: {
  fill: string;
  fold: string;
  line: string;
  shadow?: string;
}) {
  return (
    <>
      {shadow ? (
        <path d="M5.25 6.25h16.5v14H5.25z" fill={shadow} opacity=".42" />
      ) : null}
      <path d="M8 3.75h14.25l4.25 4.25v12.25H8z" fill={fill} />
      <path d="M22.25 3.75v4.25h4.25" fill={fold} />
      <path
        d="M11.25 10.25h11.25M11.25 13.25h11.25M11.25 16.25h7.75"
        stroke={line}
        strokeWidth="1.45"
        strokeLinecap="round"
      />
    </>
  );
}

export const PythonLogo: TablerIcon = forwardRef<SVGSVGElement, IconProps>(
  function PythonLogo({ size = 24, className, title, stroke, ...props }, ref) {
    void stroke;
    return (
      <svg
        ref={ref}
        viewBox="0 0 24 24"
        width={size}
        height={size}
        className={className}
        aria-hidden="true"
        {...props}
      >
        {title ? <title>{title}</title> : null}
        <path
          fill="#3776ab"
          d="M11.9 2.25c-2.58 0-3.05 1.12-3.05 1.12l.01 2.25h3.1v.68H7.63S4.5 5.94 4.5 9.35c0 3.42 2.73 3.3 2.73 3.3h1.63v-2.29s-.09-2.73 2.68-2.73h3.08s2.58.04 2.58-2.49V3.3s.39-1.05-5.3-1.05Zm-1.7 1.47a.72.72 0 1 1 0 1.44.72.72 0 0 1 0-1.44Z"
        />
        <path
          fill="#ffd43b"
          d="M12.1 21.75c2.58 0 3.05-1.12 3.05-1.12l-.01-2.25h-3.1v-.68h4.33s3.13.36 3.13-3.05c0-3.42-2.73-3.3-2.73-3.3h-1.63v2.29s.09 2.73-2.68 2.73H9.38s-2.58-.04-2.58 2.49v1.84s-.39 1.05 5.3 1.05Zm1.7-1.47a.72.72 0 1 1 0-1.44.72.72 0 0 1 0 1.44Z"
        />
      </svg>
    );
  },
);

export const SqlLogo: TablerIcon = forwardRef<SVGSVGElement, IconProps>(
  function SqlLogo({ size = 24, className, title, stroke, ...props }, ref) {
    const { t: i18nT } = useI18n();
    void stroke;
    return (
      <svg
        ref={ref}
        viewBox="0 0 24 24"
        width={size}
        height={size}
        className={className}
        aria-hidden="true"
        {...props}
      >
        {title ? <title>{title}</title> : null}
        <ellipse cx="12" cy="5.25" rx="7.25" ry="3.25" fill="#2f80ed" />
        <path
          fill="#1f6fd1"
          d="M4.75 5.25v7.95c0 1.8 3.25 3.25 7.25 3.25s7.25-1.45 7.25-3.25V5.25c0 1.8-3.25 3.25-7.25 3.25S4.75 7.05 4.75 5.25Z"
        />
        <path
          fill="#1559ae"
          d="M4.75 12.9v3.1c0 1.8 3.25 3.25 7.25 3.25s7.25-1.45 7.25-3.25v-3.1c0 1.8-3.25 3.25-7.25 3.25S4.75 14.7 4.75 12.9Z"
        />
        <text
          x="12"
          y="14.55"
          textAnchor="middle"
          fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
          fontSize="4.4"
          fontWeight="800"
          fill="#fff"
        >
          {i18nT("SQL")}
        </text>
      </svg>
    );
  },
);

export const ExaLogo = createArtifactLogo(() => (
  <>
    <rect x="3" y="3" width="18" height="18" rx="4" fill="#1E40ED" />
    <path d="M7 6.4h10l-4.05 5.62L17 17.6H7l4.05-5.58z" fill="#FFFFFF" />
    <path d="M10 8.35h4l-2 2.78zM10 15.65l2-2.78 2 2.78z" fill="#1E40ED" />
  </>
));

export const NominatimLogo = createArtifactLogo(() => (
  <>
    <path
      d="m4.5 6 4.75-1.8 5.5 1.8 4.75-1.8v12.9l-4.75 2.1-5.5-1.8-4.75 1.8z"
      fill="#7ac142"
    />
    <path d="M9.25 4.2v13.2M14.75 6v13.2" stroke="#f5f5f0" strokeWidth="1.2" />
    <circle cx="14.2" cy="10.9" r="3.25" fill="#ffffff" opacity=".96" />
    <circle
      cx="14.2"
      cy="10.9"
      r="1.65"
      fill="none"
      stroke="#1f2937"
      strokeWidth="1.35"
    />
    <path
      d="m16.45 13.15 2.9 2.9"
      stroke="#1f2937"
      strokeWidth="1.55"
      strokeLinecap="round"
    />
  </>
));

export const EntityLogo = createArtifactLogo(() => (
  <>
    <circle cx="8" cy="7" r="3" fill="#a855f7" />
    <circle cx="16" cy="7" r="3" fill="#c084fc" />
    <circle cx="12" cy="16" r="3.4" fill="#7c3aed" />
    <path
      d="m9.6 9.2 1.5 3.5m3.3-3.5-1.5 3.5"
      stroke="#f5f3ff"
      strokeWidth="1.4"
      strokeLinecap="round"
    />
  </>
));

export const ConnectorLogo = createArtifactLogo(() => (
  <>
    <rect x="4.5" y="8" width="15" height="8" rx="3" fill="#64748b" />
    <path
      d="M8 5.25v4M16 5.25v4M8 18.75v-4M16 18.75v-4"
      stroke="#e2e8f0"
      strokeWidth="1.6"
      strokeLinecap="round"
    />
    <path
      d="M9 12h6"
      stroke="#f8fafc"
      strokeWidth="1.8"
      strokeLinecap="round"
    />
  </>
));

export const DataTableLogo = createArtifactLogo(() => (
  <>
    <rect x="4" y="5" width="16" height="14" rx="2.5" fill="#0284c7" />
    <path d="M4 10h16M9 5v14M14.5 5v14" stroke="#e0f2fe" strokeWidth="1.3" />
  </>
));

export const ModelLogo = createArtifactLogo(() => (
  <>
    <rect x="5" y="5" width="14" height="14" rx="3" fill="#4f46e5" />
    <path
      d="M9 9h6v6H9zM2.75 8h2.5M2.75 12h2.5M2.75 16h2.5M18.75 8h2.5M18.75 12h2.5M18.75 16h2.5M8 2.75v2.5M12 2.75v2.5M16 2.75v2.5M8 18.75v2.5M12 18.75v2.5M16 18.75v2.5"
      stroke="#e0e7ff"
      strokeWidth="1.35"
      strokeLinecap="round"
    />
    <circle cx="12" cy="12" r="1.5" fill="#c7d2fe" />
  </>
));

export const DocumentLogo = createArtifactLogo(
  () =>
    documentSheetMark({
      fill: "#10b981",
      fold: "#6ee7b7",
      line: "#ecfdf5",
    }),
  "0 0 32 24",
);

export const DocumentWorkspaceLogo = createArtifactLogo(
  () =>
    documentSheetMark({
      fill: "#06b6d4",
      fold: "#67e8f9",
      line: "#ecfeff",
      shadow: "#0891b2",
    }),
  "0 0 32 24",
);

export const NetworkLogo = createArtifactLogo(() => (
  <>
    <path
      d="M7 8.5 12 6l5 3.5M7 8.5l1.5 7M17 9.5l-1.5 6M8.5 15.5h7"
      stroke="#93c5fd"
      strokeWidth="1.5"
    />
    <circle cx="7" cy="8.5" r="2.5" fill="#2563eb" />
    <circle cx="12" cy="6" r="2.5" fill="#60a5fa" />
    <circle cx="17" cy="9.5" r="2.5" fill="#1d4ed8" />
    <circle cx="8.5" cy="15.5" r="2.5" fill="#3b82f6" />
    <circle cx="15.5" cy="15.5" r="2.5" fill="#0ea5e9" />
  </>
));

export const CodebookLogo = createArtifactLogo(() => (
  <>
    <rect x="5" y="4" width="14" height="16" rx="3" fill="#d97706" />
    <path
      d="M8.5 8.5h7M8.5 12h5.5M8.5 15.5h7"
      stroke="#fffbeb"
      strokeWidth="1.35"
      strokeLinecap="round"
    />
    <circle cx="7" cy="8.5" r="1" fill="#fcd34d" />
    <circle cx="7" cy="12" r="1" fill="#fcd34d" />
    <circle cx="7" cy="15.5" r="1" fill="#fcd34d" />
  </>
));

export const SpreadsheetLogo = createArtifactLogo(() => (
  <>
    <path d="M6 3.5h8l4 4v13H6z" fill="#16a34a" />
    <path d="M14 3.5v4h4" fill="#86efac" />
    <path
      d="M8.5 11h7M8.5 14h7M8.5 17h7M11 9v9M14 9v9"
      stroke="#f0fdf4"
      strokeWidth="1.05"
    />
  </>
));

export const AnalysisLogo = createArtifactLogo(() => (
  <>
    <rect x="4.5" y="4.5" width="15" height="15" rx="3" fill="#6366f1" />
    <path
      d="M8 15.5v-3M12 15.5v-7M16 15.5v-5"
      stroke="#eef2ff"
      strokeWidth="2"
      strokeLinecap="round"
    />
  </>
));

export const GeographicLogo = createArtifactLogo(() => (
  <>
    <path d="m4.5 6.5 5-2 5 2 5-2v13l-5 2-5-2-5 2z" fill="#0f766e" />
    <path d="M9.5 4.5v13M14.5 6.5v13" stroke="#ccfbf1" strokeWidth="1.25" />
    <path
      d="M7 12c2-2.25 4.75-2.25 7.5.25 1.3 1.18 2.2 1.15 3 .5"
      stroke="#5eead4"
      strokeWidth="1.2"
      fill="none"
    />
  </>
));

export const OperationsLogo = createArtifactLogo(() => (
  <>
    <rect x="4" y="4" width="16" height="16" rx="3.5" fill="#b45309" />
    <path
      d="M8 8.5h4.25M8 12h7.5M8 15.5h4.25"
      stroke="#fef3c7"
      strokeWidth="1.45"
      strokeLinecap="round"
    />
    <path
      d="M15.5 8.25l1.15 1.15 2.05-2.35M15.5 15.25l1.15 1.15 2.05-2.35"
      stroke="#fde68a"
      strokeWidth="1.35"
      strokeLinecap="round"
      strokeLinejoin="round"
      fill="none"
    />
  </>
));

export const DashboardLogo = createArtifactLogo(() => (
  <>
    <rect x="4" y="5" width="16" height="14" rx="2.5" fill="#ea580c" />
    <rect x="6.5" y="7.5" width="5" height="4" rx="1" fill="#ffedd5" />
    <rect x="12.5" y="7.5" width="5" height="4" rx="1" fill="#fed7aa" />
    <rect x="6.5" y="12.75" width="11" height="3.75" rx="1" fill="#fdba74" />
  </>
));

export const WorkflowAutomationLogo = createArtifactLogo(() => (
  <>
    <path
      d="M6.5 6.5h4.25v4.25H6.5zM13.25 3.75h4.25V8h-4.25zM13.25 14h4.25v4.25h-4.25z"
      fill="#0d9488"
    />
    <path
      d="M10.75 8.6h1.45c1.15 0 2.08-.93 2.08-2.08v-.35M10.75 8.6h1.45c1.15 0 2.08.93 2.08 2.08v3.32"
      stroke="#99f6e4"
      strokeWidth="1.5"
      strokeLinecap="round"
      fill="none"
    />
    <circle cx="8.63" cy="8.63" r="1" fill="#ccfbf1" />
    <circle cx="15.38" cy="5.88" r="1" fill="#ccfbf1" />
    <circle cx="15.38" cy="16.13" r="1" fill="#ccfbf1" />
  </>
));

export const AppRuntimeLogo = createArtifactLogo(() => (
  <>
    <rect x="3.5" y="4" width="17" height="16" rx="2.5" fill="#2563eb" />
    <path d="M3.5 8h17" stroke="#bfdbfe" strokeWidth="1.25" />
    <circle cx="6.25" cy="6" r=".7" fill="#dbeafe" />
    <circle cx="8.5" cy="6" r=".7" fill="#93c5fd" />
    <path d="m10 10 5 3-5 3z" fill="#ecfeff" />
    <path
      d="M17.25 10v6"
      stroke="#67e8f9"
      strokeWidth="1.4"
      strokeLinecap="round"
    />
  </>
));

export const OntologyStudioLogo = createArtifactLogo(() => (
  <>
    <circle cx="12" cy="5.5" r="2.75" fill="#7c3aed" />
    <circle cx="6" cy="16.5" r="2.75" fill="#a855f7" />
    <circle cx="18" cy="16.5" r="2.75" fill="#c084fc" />
    <path
      d="M10.75 7.6 7.25 14.4M13.25 7.6l3.5 6.8M8.75 16.5h6.5"
      stroke="#ede9fe"
      strokeWidth="1.5"
      strokeLinecap="round"
    />
  </>
));

export const PublicationLogo = createArtifactLogo(() => (
  <>
    <path d="M7 4h10v16l-5-3-5 3z" fill="#e11d48" />
    <path
      d="M9.5 8h5M9.5 11h5"
      stroke="#fff1f2"
      strokeWidth="1.3"
      strokeLinecap="round"
    />
  </>
));

export const PrimitiveBundleLogo = createArtifactLogo(() => (
  <>
    <rect x="4.5" y="5" width="8.6" height="8.6" rx="1.7" fill="#8b5cf6" />
    <circle cx="15.7" cy="9.2" r="4.15" fill="#0ea5e9" />
    <path d="m12 12.4 4.6 7.35H7.4z" fill="#f59e0b" />
  </>
));

export const ConversationLogo = createArtifactLogo(() => (
  <>
    <path
      d="M6.8 4.5h10.4A2.8 2.8 0 0 1 20 7.3v5.9a2.8 2.8 0 0 1-2.8 2.8H10l-4.6 3.9v-3.9h-.6A2.8 2.8 0 0 1 4 13.2V7.3a2.8 2.8 0 0 1 2.8-2.8Z"
      fill="#c026d3"
    />
    <path
      d="M8.4 8.6h7.2M8.4 11.6h4.8"
      stroke="#fdf4ff"
      strokeWidth="1.4"
      strokeLinecap="round"
    />
  </>
));

export const FileLogo = createArtifactLogo(() => (
  <>
    <path d="M7 3.75h8.6L21 9.15v11.1H7z" fill="#64748b" />
    <path d="M15.6 3.75v5.4H21" fill="#94a3b8" />
    <path
      d="M10.2 12.1h7.6M10.2 15h7.6M10.2 17.9h4.5"
      stroke="#f8fafc"
      strokeWidth="1.35"
      strokeLinecap="round"
    />
    <path d="M4 7.25h3v13H4z" fill="#334155" opacity=".85" />
  </>
));

export { VideoLogo, VideoWorkspaceLogo } from "./videoLogos";

export const ASSET_KIND_LOGOS: Record<AssetKind, TablerIcon> = {
  entity: EntityLogo,
  ontology_operation: OperationsLogo,
  tabular_ontology_mapping: EntityLogo,
  connector: ConnectorLogo,
  datatable: DataTableLogo,
  document: DocumentLogo,
  file: FileLogo,
  video: VideoLogo,
  video_workspace: VideoWorkspaceLogo,
  document_workspace: DocumentWorkspaceLogo,
  network_mapping: NetworkLogo,
  network_workspace: NetworkLogo,
  published_dataset: PublicationLogo,
  transform: SqlLogo,
  workflow_automation: WorkflowAutomationLogo,
  spreadsheet_workspace: SpreadsheetLogo,
  ontology_workspace: OntologyStudioLogo,
  ontology_studio: OntologyStudioLogo,
  app_workspace: AppRuntimeLogo,
  model: ModelLogo,
};

export const WORKSPACE_KIND_LOGOS: Record<WorkspaceKind, TablerIcon> = {
  network: NetworkLogo,
  document_workspace: DocumentWorkspaceLogo,
  transform: SqlLogo,
  workflow_automation: WorkflowAutomationLogo,
  spreadsheet: SpreadsheetLogo,
  publication: PublicationLogo,
  ontology: OntologyStudioLogo,
  app: AppRuntimeLogo,
  model: ModelLogo,
  video: VideoWorkspaceLogo,
};

export const PUBLICATION_SOURCE_LOGOS: Record<
  PublicationSourceType,
  TablerIcon
> = {
  network: NetworkLogo,
  document_workspace: DocumentWorkspaceLogo,
  spreadsheet: SpreadsheetLogo,
  transform: SqlLogo,
};

export const TRANSFORM_KIND_LOGOS: Record<string, TablerIcon> = {
  sql: SqlLogo,
  python: PythonLogo,
  managed: SqlLogo,
};

export function getTransformKindLogo(
  kind: string | null | undefined,
): TablerIcon {
  return kind ? (TRANSFORM_KIND_LOGOS[kind] ?? SqlLogo) : SqlLogo;
}
