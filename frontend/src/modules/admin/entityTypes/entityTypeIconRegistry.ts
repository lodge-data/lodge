import {
  IconBox,
  IconBuilding,
  IconBuildingFactory,
  IconBuildingStore,
  IconBuildingWarehouse,
  IconCalendar,
  IconChecklist,
  IconDatabase,
  IconFileText,
  IconHeart,
  IconListDetails,
  IconMail,
  IconMapPin,
  IconPackage,
  IconPhone,
  IconRoute,
  IconSchool,
  IconShoppingCart,
  IconTool,
  IconTruckDelivery,
  IconUser,
  IconUsers,
  IconWorld,
  type TablerIcon,
} from "@tabler/icons-react";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export const ENTITY_TYPE_ICON_OPTIONS: Array<{
  key: string;
  label: LocalizedText;
  Icon: TablerIcon;
}> = [
  { key: "box", label: defineText("General object"), Icon: IconBox },
  { key: "user", label: defineText("Person"), Icon: IconUser },
  { key: "users", label: defineText("People"), Icon: IconUsers },
  {
    key: "building",
    label: defineText("Organization or place"),
    Icon: IconBuilding,
  },
  {
    key: "building-store",
    label: defineText("Store"),
    Icon: IconBuildingStore,
  },
  {
    key: "building-factory",
    label: defineText("Factory"),
    Icon: IconBuildingFactory,
  },
  {
    key: "building-warehouse",
    label: defineText("Warehouse"),
    Icon: IconBuildingWarehouse,
  },
  { key: "world", label: defineText("World or region"), Icon: IconWorld },
  { key: "map-pin", label: defineText("Location"), Icon: IconMapPin },
  { key: "route", label: defineText("Route"), Icon: IconRoute },
  { key: "truck", label: defineText("Vehicle"), Icon: IconTruckDelivery },
  {
    key: "package",
    label: defineText("Package or shipment"),
    Icon: IconPackage,
  },
  { key: "file", label: defineText("Document"), Icon: IconFileText },
  { key: "calendar", label: defineText("Event"), Icon: IconCalendar },
  {
    key: "checklist",
    label: defineText("Task or process"),
    Icon: IconChecklist,
  },
  {
    key: "shopping-cart",
    label: defineText("Order or purchase"),
    Icon: IconShoppingCart,
  },
  {
    key: "list-details",
    label: defineText("Line item or details"),
    Icon: IconListDetails,
  },
  { key: "database", label: defineText("Dataset"), Icon: IconDatabase },
  { key: "mail", label: defineText("Message"), Icon: IconMail },
  { key: "phone", label: defineText("Contact"), Icon: IconPhone },
  { key: "heart", label: defineText("Health or care"), Icon: IconHeart },
  { key: "school", label: defineText("Education"), Icon: IconSchool },
  { key: "tool", label: defineText("Equipment"), Icon: IconTool },
];

export function resolveEntityTypeIcon(
  iconKey: string | null | undefined,
): TablerIcon {
  return (
    ENTITY_TYPE_ICON_OPTIONS.find((option) => option.key === iconKey)?.Icon ??
    IconBox
  );
}

export function iconKeyFromExportName(exportName: string): string {
  return exportName
    .replace(/^Icon/, "")
    .replace(/([a-z0-9])([A-Z])/g, "$1-$2")
    .replace(/([A-Z])([A-Z][a-z])/g, "$1-$2")
    .toLowerCase();
}

export function iconExportNameFromKey(iconKey: string): string {
  return `Icon${iconKey
    .split("-")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join("")}`;
}

export function iconLabelFromKey(iconKey: string): string {
  return iconKey
    .split("-")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
