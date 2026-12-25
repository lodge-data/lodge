import { createRoot } from "react-dom/client";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { ScopedAuthProvider } from "../../src/providers/AuthProvider";
import { ConfirmProvider } from "../../src/providers/ConfirmProvider";
import { AppNavigationHistoryProvider } from "../../src/modules/navigation/AppNavigationHistory";
import { DataTableInfoPage } from "../../src/pages/DataTableInfoPage";
import { DocumentInfoPage } from "../../src/pages/DocumentInfoPage";
import { ProjectTransformsListPage } from "../../src/pages/ProjectTransformsListPage";
import { ActiveProjectProvider } from "../../src/hooks/useActiveProject";
import "../../src/index.css";

const view = new URLSearchParams(location.search).get("view") ?? "table";
const initial =
  view === "document"
    ? "/projects/project/documents/document"
    : view === "transforms"
      ? "/projects/project/transforms"
      : "/projects/project/tables/table";
document.documentElement.classList.add("dark");
createRoot(document.getElementById("root")!).render(
  <MemoryRouter
    initialEntries={[
      initial +
        (new URLSearchParams(location.search).has("citation")
          ? "#paragraph=2"
          : ""),
    ]}
  >
    <ScopedAuthProvider user={null}>
      <ActiveProjectProvider>
        <ConfirmProvider>
          <AppNavigationHistoryProvider>
            <main className="h-screen min-w-0 bg-background text-foreground">
              <Routes>
                <Route
                  path="/projects/:projectId/tables/:assetId"
                  element={<DataTableInfoPage />}
                />
                <Route
                  path="/projects/:projectId/documents/:assetId"
                  element={<DocumentInfoPage />}
                />
                <Route
                  path="/projects/:projectId/transforms"
                  element={<ProjectTransformsListPage />}
                />
              </Routes>
            </main>
          </AppNavigationHistoryProvider>
        </ConfirmProvider>
      </ActiveProjectProvider>
    </ScopedAuthProvider>
  </MemoryRouter>,
);
