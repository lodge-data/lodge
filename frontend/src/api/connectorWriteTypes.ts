/** One writable provider record type, from the backend writer registry
 *  (`WriteRecordType` in backend/core/connectors/writers). */
export interface ConnectorWriteRecordType {
  name: string;
  /** Plain-language name, e.g. "Slack message". */
  label: string;
  operations: string[];
  /** Provider fields a confirmed write returns (mappable to action inputs). */
  output_fields: string[];
  /** Fields an author fills from action inputs; empty when the record is one object input. */
  fields: ConnectorWriteField[];
  /** Plain words for an operation where "Create <name>" would be jargon. */
  action_labels?: Record<string, string>;
}

/** One provider field. `operations` lists where it applies (empty: all);
 *  `text` is one value, `list` one value per line, and `mapping` one
 *  `name = value` pair per line. */
export interface ConnectorWriteField {
  name: string;
  /** Plain name shown to authors, e.g. "Reply in thread". */
  label: string;
  description: string;
  required_for: string[];
  kind: "text" | "list" | "mapping" | "json";
  operations: string[];
}
