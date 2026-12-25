import { createContext, useContext } from "react";
import type { FieldOptions } from "./api";

export const FieldSuggestions = createContext<FieldOptions>({
  properties: [],
  record_types: [],
  relationships: [],
});
export const useFieldSuggestions = () => useContext(FieldSuggestions);

