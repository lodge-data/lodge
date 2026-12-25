import { createRoot } from "react-dom/client";
import { useRef, useState } from "react";
import { CollaboraEditor } from "../../src/modules/document-workspaces/CollaboraEditor";
import { setApiFetchTransport } from "../../src/api/client";
import "../../src/index.css";

const calls = new Map<string, number>();
setApiFetchTransport(async (path) => {
  const count = (calls.get(path) ?? 0) + 1;
  calls.set(path, count);
  const mode = path.includes("broken") && count === 1 ? "fail" : "success";
  return Response.json({
    cool_url: `${location.origin}/tests/fixtures/collabora-frame.html?mode=${mode}`,
    wopi_src: `${location.origin}/api/wopi/files/fixture`,
    access_token: `fixture-session-${count}`,
    access_token_ttl: Date.now() + 3_600_000,
    view_only: false,
  });
});

export function Proof() {
  const [workspace, setWorkspace] = useState("working");
  const [saved, setSaved] = useState(false);
  const save = useRef<(() => Promise<void>) | null>(null);
  return <main className="flex h-screen flex-col">
    <nav className="flex items-center gap-3 border-b p-2">
      <button onClick={() => { calls.clear(); setWorkspace("broken"); }}>Open failing document</button>
      <button onClick={() => void save.current?.().then(() => setSaved(true))}>Save document</button>
      <output>{saved ? "Saved" : "Unsaved"}</output>
    </nav>
    <div className="min-h-0 flex-1"><CollaboraEditor workspaceId={workspace} saveRef={save} /></div>
  </main>;
}
createRoot(document.getElementById("root")!).render(<Proof />);
