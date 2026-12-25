import { describe, expect, it } from "vitest";

import type { ConnectorTypeSpec } from "@/api/types";
import { filterConnectorTypes } from "./helpers";

const spec = (connector_type: string, display_name: string) =>
  ({ connector_type, display_name }) as ConnectorTypeSpec;

describe("connector library search", () => {
  const types = [spec("twilio", "Twilio SMS"), spec("lodge_sms", "Lodge texting"), spec("gmail", "Gmail")];

  it("matches the description a user reads, not only the name", () => {
    expect(filterConnectorTypes(types, "text").map((item) => item.connector_type)).toEqual([
      "twilio",
      "lodge_sms",
    ]);
    expect(filterConnectorTypes(types, "SMS").map((item) => item.connector_type)).toEqual([
      "twilio",
      "lodge_sms",
    ]);
  });

  it("lists everything for an empty search", () => {
    expect(filterConnectorTypes(types, "  ")).toHaveLength(3);
  });
});
