import { createRoot } from "react-dom/client";
import { useState } from "react";
import { AssetSharingEditor } from "../../src/modules/members/AssetSharingEditor";
import { ScopedAuthProvider } from "../../src/providers/AuthProvider";
import { setApiFetchTransport } from "../../src/api/client";
import type { User } from "../../src/api/types";
import type {
  AssetSharing,
  Recipient,
} from "../../src/modules/members/assetSharingApi";
import "../../src/index.css";

const people: Recipient[] = [
  { principal_kind: "user", principal_id: "owner", label: "Owner" },
  { principal_kind: "user", principal_id: "avery", label: "Avery" },
  { principal_kind: "group", principal_id: "team", label: "Operations team" },
];
let sharing: AssetSharing = {
  restricted: true,
  revision: "1",
  recipients: [people[0]],
  latest_job_id: null,
};
let saved = "";
setApiFetchTransport(async (path, init) => {
  if (path.includes("/options?")) {
    const params = new URL(path, location.origin).searchParams;
    const query = params.get("search")?.toLowerCase() ?? "";
    const options = people.filter((person) =>
      person.label.toLowerCase().includes(query),
    );
    return Response.json({ options, total: options.length, has_more: false });
  }
  if (init?.method === "PUT") {
    const payload = JSON.parse(String(init.body));
    saved = JSON.stringify(payload);
    sharing = {
      ...sharing,
      restricted: payload.restricted,
      revision: "2",
      recipients: payload.recipients.map(
        (r: Recipient) =>
          people.find((p) => p.principal_id === r.principal_id) ?? r,
      ),
    };
  }
  return Response.json(sharing);
});
export function Proof() {
  const [audit, setAudit] = useState("");
  return (
    <ScopedAuthProvider
      user={
        {
          user_id: "owner",
          email: "owner@example.test",
          display_name: "Owner",
        } as User
      }
    >
      <main
        className="mx-auto mt-12 w-[min(480px,calc(100%-32px))] rounded-xl border p-6"
        role="dialog"
        aria-label="Share report"
      >
        <AssetSharingEditor
          base="/projects/fixture/assets/document/report/sharing"
          onSaved={() => setAudit(saved)}
        />
        <output aria-label="Saved recipient count">
          {audit ? JSON.parse(audit).recipients.length : 1}
        </output>
      </main>
    </ScopedAuthProvider>
  );
}
createRoot(document.getElementById("root")!).render(<Proof />);
