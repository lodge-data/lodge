import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type AssetInfoLoadingVariant =
  "facts" | "timeline" | "preview" | "profile" | "schema";

export interface AssetInfoLoadingSectionSpec {
  className?: string;
  titleWidth?: string;
  rows?: number;
  variant?: AssetInfoLoadingVariant;
}

export interface AssetInfoLoadingProfile {
  label: LocalizedText;
  titleWidth: string;
  subtitleWidth: string;
  actionCount: number;
  sections: AssetInfoLoadingSectionSpec[];
}

export type AssetInfoLoadingProfileKind =
  "document" | "file" | "datatable" | "entity" | "generic";

export const ASSET_INFO_LOADING_PROFILES: Record<
  AssetInfoLoadingProfileKind,
  AssetInfoLoadingProfile
> = {
  document: {
    label: defineText("Loading document profile"),
    titleWidth: "w-72",
    subtitleWidth: "w-64",
    actionCount: 4,
    sections: [
      { titleWidth: "w-20", rows: 3, variant: "facts" },
      { titleWidth: "w-28", rows: 4 },
      {
        className: "xl:col-span-2",
        titleWidth: "w-32",
        rows: 4,
        variant: "preview",
      },
      {
        className: "xl:col-span-2",
        titleWidth: "w-36",
        rows: 5,
        variant: "timeline",
      },
    ],
  },
  file: {
    label: defineText("Loading file profile"),
    titleWidth: "w-60",
    subtitleWidth: "w-72",
    actionCount: 2,
    sections: [
      { titleWidth: "w-20", rows: 4, variant: "facts" },
      { titleWidth: "w-24", rows: 2 },
      {
        className: "xl:col-span-2",
        titleWidth: "w-32",
        rows: 4,
        variant: "preview",
      },
      {
        className: "xl:col-span-2",
        titleWidth: "w-28",
        rows: 4,
        variant: "timeline",
      },
    ],
  },
  datatable: {
    label: defineText("Loading table profile"),
    titleWidth: "w-64",
    subtitleWidth: "w-44",
    actionCount: 3,
    sections: [
      {
        className: "xl:col-span-2",
        titleWidth: "w-20",
        rows: 6,
        variant: "schema",
      },
      { titleWidth: "w-28", rows: 4, variant: "facts" },
      { titleWidth: "w-24", rows: 4 },
      {
        className: "xl:col-span-2",
        titleWidth: "w-32",
        rows: 5,
        variant: "timeline",
      },
    ],
  },
  entity: {
    label: defineText("Loading entity profile"),
    titleWidth: "w-56",
    subtitleWidth: "w-40",
    actionCount: 2,
    sections: [
      {
        className: "xl:col-span-2",
        titleWidth: "w-16",
        rows: 6,
        variant: "profile",
      },
      { titleWidth: "w-28", rows: 4, variant: "facts" },
      { titleWidth: "w-24", rows: 4 },
      {
        className: "xl:col-span-2",
        titleWidth: "w-36",
        rows: 6,
        variant: "timeline",
      },
    ],
  },
  generic: {
    label: defineText("Loading profile"),
    titleWidth: "w-72",
    subtitleWidth: "w-52",
    actionCount: 1,
    sections: [
      { titleWidth: "w-24", rows: 3, variant: "profile" },
      { titleWidth: "w-28", rows: 4, variant: "facts" },
      {
        className: "xl:col-span-2",
        titleWidth: "w-36",
        rows: 5,
        variant: "schema",
      },
      {
        className: "xl:col-span-2",
        titleWidth: "w-32",
        rows: 4,
        variant: "timeline",
      },
    ],
  },
};

export function assetInfoLoadingProfileForPath(
  pathname: string,
): AssetInfoLoadingProfile {
  if (/\/documents\/[^/]+\/?$/.test(pathname)) {
    return ASSET_INFO_LOADING_PROFILES.document;
  }
  if (/\/files\/[^/]+\/?$/.test(pathname)) {
    return ASSET_INFO_LOADING_PROFILES.file;
  }
  if (/\/tables\/[^/]+\/?$/.test(pathname)) {
    return ASSET_INFO_LOADING_PROFILES.datatable;
  }
  if (/\/entities\/[^/]+\/?$/.test(pathname)) {
    return ASSET_INFO_LOADING_PROFILES.entity;
  }
  return ASSET_INFO_LOADING_PROFILES.generic;
}
