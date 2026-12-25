import type { ConnectorFieldSchema, SchemaFormValue } from "@/api/types";

export interface SchemaFormDataTableOption {
  id: string;
  displayName: string;
  columns: { name: string; type?: string | null }[];
  rowCount?: number;
}

export interface FieldRendererProps {
  fieldName: string;
  schema: ConnectorFieldSchema;
  value: unknown;
  onChange: (next: unknown) => void;
  error?: string;
  isRequired: boolean;
  fieldId: string;
  formValue: SchemaFormValue;
  datatableOptions: SchemaFormDataTableOption[];
  datatablesLoading: boolean;
}

export type PropertyEntry = [string, ConnectorFieldSchema];
