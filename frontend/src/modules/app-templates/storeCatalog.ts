import { defineText, type LocalizedText } from "@/lib/i18n";

import {
  APP_TEMPLATE_CATEGORIES,
  type AppTemplate,
  type AppTemplateCategory,
} from "./api";

export const CATEGORY_LABELS: Record<AppTemplateCategory, LocalizedText> = {
  sales: defineText("Sales and customers"),
  operations: defineText("Operations"),
  projects: defineText("Projects and tasks"),
  service: defineText("Service and support"),
  people: defineText("People and hiring"),
  finance: defineText("Finance"),
  inventory: defineText("Assets and inventory"),
};

/** The words a store search matches: the card, the publisher, and the record
 *  and link types the template asks the installer to connect. */
function searchText(template: AppTemplate): string {
  return [
    template.name,
    template.description ?? "",
    template.organization_name ?? "",
    ...template.entity_types.map((socket) => socket.display_name),
    ...template.relationship_types.map((socket) => socket.display_name),
    ...template.contents.operation_types,
  ]
    .join("\n")
    .toLocaleLowerCase();
}

/** Templates matching every word of ``query`` and, when one is chosen, filed
 *  under ``category``. Order is kept. */
export function filterTemplates(
  templates: readonly AppTemplate[],
  query: string,
  category: AppTemplateCategory | null,
): AppTemplate[] {
  const words = query.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  return templates.filter((template) => {
    if (category !== null && template.category !== category) return false;
    if (words.length === 0) return true;
    const text = searchText(template);
    return words.every((word) => text.includes(word));
  });
}

/** Categories at least one template is filed under, in store order. */
export function categoriesIn(
  templates: readonly AppTemplate[],
): AppTemplateCategory[] {
  const used = new Set(templates.map((template) => template.category));
  return APP_TEMPLATE_CATEGORIES.filter((category) => used.has(category));
}

/** What a new project is offered first: the templates Lodge publishes for
 *  everyone. A project that sees none of those is offered all it can install. */
export function featuredTemplates(
  templates: readonly AppTemplate[],
): AppTemplate[] {
  const lodge = templates.filter(
    (template) => template.visibility === "everyone",
  );
  return lodge.length > 0 ? lodge : [...templates];
}
