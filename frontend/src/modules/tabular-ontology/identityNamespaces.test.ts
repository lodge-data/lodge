import { describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import { listIdentityNamespaces } from "./api";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));

describe("identity namespace options", () => {
  it("returns one option per name and prefers the tenant's own row", async () => {
    vi.mocked(apiFetch).mockResolvedValue([
      { name: "doi", display_name: "DOI", tenant_id: null },
      { name: "doi", display_name: "DOI (tenant)", tenant_id: "t1" },
      { name: "pmid", display_name: "PubMed ID", tenant_id: "t1" },
      { name: "pmid", display_name: "PMID", tenant_id: null },
      { name: "orcid", display_name: "ORCID", tenant_id: null },
    ]);

    const options = await listIdentityNamespaces();

    expect(apiFetch).toHaveBeenCalledWith("/admin/identity-namespaces");
    expect(options).toEqual([
      { name: "doi", display_name: "DOI (tenant)", tenant_id: "t1" },
      { name: "pmid", display_name: "PubMed ID", tenant_id: "t1" },
      { name: "orcid", display_name: "ORCID", tenant_id: null },
    ]);
  });
});
