import { useState } from "react";
import { createRoot } from "react-dom/client";
import "../../src/index.css";
import { WorkspaceFullscreen } from "../../src/modules/research-agent/WorkspaceFullscreen";
import {
  Dialog,
  DialogContent,
  DialogTitle,
} from "../../src/components/ui/dialog";
import { Toaster } from "sonner";
function Fixture() {
  const [show, setShow] = useState(true);
  const [dialog, setDialog] = useState(false);
  return (
    <>
      <Toaster />
      <button onClick={() => setShow(!show)} id="outside">
        Outer navigation
      </button>
      <div
        style={{
          height: "70vh",
          width: "70vw",
          margin: "30px",
          border: "1px solid gray",
        }}
      >
        {show && (
          <WorkspaceFullscreen
            chrome={
              <>
                <button id="tab">Workspace tab</button>
                <button data-workspace-reveal-shell>Show chat</button>
              </>
            }
          >
            <div className="relative min-h-0 flex-1">
              <div data-workspace-toolbar className="h-8 bg-background">
                <button onClick={() => setDialog(true)}>Open dialog</button>
              </div>
              <input aria-label="Draft" defaultValue="Saved text" />
              <iframe
                title="Preview"
                srcDoc='<button onclick="this.textContent=Number(this.textContent)+1">0</button>'
                style={{ width: "100%", height: "80%" }}
              />
              <button onClick={() => setShow(false)}>Unmount workspace</button>
            </div>
          </WorkspaceFullscreen>
        )}
      </div>
      <Dialog open={dialog} onOpenChange={setDialog}>
        <DialogContent>
          <DialogTitle>Workspace dialog</DialogTitle>
          <input aria-label="Dialog input" />
        </DialogContent>
      </Dialog>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<Fixture />);
