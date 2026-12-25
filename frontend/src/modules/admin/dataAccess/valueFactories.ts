import type { Step, Values } from "./api";

export const emptyStep = (): Step => ({
  domain: "entity",
  relationship_type: "",
  direction: "outgoing",
});
export const newValue = (source: Values["source"]): Values =>
  source === "constant"
    ? { source, values: [] }
    : source === "related"
      ? { source, path: [emptyStep()], value: { source: "record_id" } }
      : source === "record_id"
        ? { source }
        : source === "identifier"
          ? { source, namespace_id: "", key_prefix: "" }
          : source === "alternatives"
            ? {
                source,
                any_of: [{ all_of: [{ source: "constant", values: [] }] }],
              }
            : { source, path: source === "field" ? ["properties", ""] : [""] };
