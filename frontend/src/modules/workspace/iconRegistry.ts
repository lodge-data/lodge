/**
 * Map from the backend manifest's ``icon`` string to a Tabler icon
 * component. The backend names icons by kebab-case identifier (e.g.
 * ``"chat-bubble-left-right"``); the frontend resolves the actual
 * React component here so the manifest stays JSON-serializable.
 *
 * Adding a new asset kind backend-side that uses an unmapped icon
 * gracefully falls back to ``IconBox`` — the gallery renders rather
 * than crashing on a missing entry.
 */

import { IconBox, IconLink, type TablerIcon } from "@tabler/icons-react";
import {
  AnalysisLogo,
  CodebookLogo,
  DataTableLogo,
  DocumentLogo,
  EntityLogo,
  ExaLogo,
  FileLogo,
  NetworkLogo,
  NominatimLogo,
  PublicationLogo,
  PythonLogo,
  SqlLogo,
  VideoLogo,
  VideoWorkspaceLogo,
} from "./runtimeLogos";

const ICON_BY_NAME: Record<string, TablerIcon> = {
  "user-group": EntityLogo,
  "table-cells": DataTableLogo,
  "document-text": DocumentLogo,
  file: FileLogo,
  video: VideoLogo,
  "video-workspace": VideoWorkspaceLogo,
  link: IconLink,
  share: NetworkLogo,
  "chat-bubble-left-right": CodebookLogo,
  beaker: PythonLogo,
  bookmark: PublicationLogo,
  bolt: SqlLogo,
  chart: AnalysisLogo,
  exa: ExaLogo,
  nominatim: NominatimLogo,
  python: PythonLogo,
  sql: SqlLogo,
};

export function resolveIcon(iconName: string): TablerIcon {
  return ICON_BY_NAME[iconName] ?? IconBox;
}
