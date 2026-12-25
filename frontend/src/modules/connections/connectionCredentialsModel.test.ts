import { describe, expect, it, vi } from "vitest";
import type { ConnectorTypeSpec } from "@/api/types";

vi.mock("@/lib/i18n", async (original) => ({
  ...(await original<typeof import("@/lib/i18n")>()),
  defineSourceText: (text: string) => text,
}));
import {
  credentialsForm,
  currentScheme,
  missingFields,
  rotationBody,
  signInFor,
} from "./connectionCredentialsModel";

const httpDataset = {
  connector_type: "http_dataset",
  display_name: "HTTP Dataset",
  supports_oauth: false,
  config_schema: {
    type: "object",
    properties: {
      auth_type: { type: "string", enum: ["none", "api_key_header", "basic"] },
      auth_header_name: { type: "string", title: "Auth header name" },
      auth_value_prefix: { type: "string", title: "Auth header value prefix" },
      auth_username: { type: "string", title: "Basic auth username" },
    },
  },
  credentials_schema: {
    type: "object",
    properties: {
      api_key: { type: "string", title: "API key / token", format: "password" },
      password: {
        type: "string",
        title: "Basic auth password",
        format: "password",
      },
    },
  },
  auth: {
    selector: "auth_type",
    schemes: {
      none: {
        title: "No sign-in",
        settings: [],
        optional_settings: [],
        credentials: [],
      },
      api_key_header: {
        title: "API key in a request header",
        settings: ["auth_header_name"],
        optional_settings: ["auth_value_prefix"],
        credentials: ["api_key"],
      },
      basic: {
        title: "Username and password",
        settings: ["auth_username"],
        optional_settings: [],
        credentials: ["password"],
      },
    },
  },
} as unknown as ConnectorTypeSpec;

describe("connection credentials form", () => {
  it("shows only what the chosen scheme needs, with saved secrets marked", () => {
    const form = credentialsForm(httpDataset, "api_key_header", ["api_key"]);
    expect(form.selector).toBe("auth_type");
    expect(form.schemeOptions.map((option) => option.label)).toEqual([
      "No sign-in",
      "API key in a request header",
      "Username and password",
    ]);
    expect(form.settings).toEqual([
      expect.objectContaining({ key: "auth_header_name", required: true }),
      expect.objectContaining({ key: "auth_value_prefix", required: false }),
    ]);
    expect(form.secrets).toEqual([
      expect.objectContaining({
        key: "api_key",
        title: "API key / token",
        saved: true,
      }),
    ]);
  });

  it("defaults to the first scheme and falls back to the schema's required list", () => {
    expect(currentScheme(httpDataset, {})).toBe("none");
    expect(currentScheme(httpDataset, { auth_type: "basic" })).toBe("basic");
    const plain = {
      ...httpDataset,
      auth: null,
      credentials_schema: {
        type: "object",
        required: ["api_token"],
        properties: {
          api_token: { type: "string" },
          region: { type: "string" },
        },
      },
    } as unknown as ConnectorTypeSpec;
    const form = credentialsForm(plain, currentScheme(plain, {}), []);
    expect(form.selector).toBeNull();
    expect(
      form.secrets.map((item) => [item.key, item.title, item.required]),
    ).toEqual([
      ["api_token", "Api token", true],
      ["region", "Region", false],
    ]);
  });

  it("a saved secret satisfies its requirement, an empty required setting does not", () => {
    const form = credentialsForm(httpDataset, "api_key_header", ["api_key"]);
    expect(missingFields(form, { auth_header_name: "X-API-Key" }, {})).toEqual(
      [],
    );
    expect(missingFields(form, { auth_header_name: " " }, {})).toEqual([
      "auth header name",
    ]);
    const unsaved = credentialsForm(httpDataset, "basic", []);
    expect(missingFields(unsaved, { auth_username: "jordan" }, {})).toEqual([
      "basic auth password",
    ]);
  });

  it("sends typed secrets and changed settings only, keeping the rest stored", () => {
    const initial = {
      auth_type: "api_key_header",
      auth_header_name: "X-API-Key",
    };
    const form = credentialsForm(httpDataset, "api_key_header", ["api_key"]);
    expect(
      rotationBody(form, initial, initial, { api_key: "  new-key " }),
    ).toEqual({
      credentials: { api_key: "new-key" },
      keep_existing: true,
    });
    const switched = credentialsForm(httpDataset, "basic", ["api_key"]);
    expect(
      rotationBody(
        switched,
        initial,
        { ...initial, auth_type: "basic", auth_username: "jordan" },
        { password: "pw" },
      ),
    ).toEqual({
      credentials: { password: "pw" },
      keep_existing: true,
      auth_settings: { auth_type: "basic", auth_username: "jordan" },
    });
  });

  it("tells provider sign-in, typed fields and no sign-in apart", () => {
    expect(signInFor(httpDataset)).toBe("fields");
    expect(signInFor({ ...httpDataset, supports_oauth: true })).toBe(
      "provider",
    );
    expect(
      signInFor({
        ...httpDataset,
        credentials_schema: { type: "object", properties: {} },
      }),
    ).toBe("none");
    expect(signInFor(undefined)).toBe("none");
  });
});
