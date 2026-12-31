import { lazy, Suspense, useState } from "react";

import { useAuth } from "@/providers/AuthProvider";
import { readProgress } from "./model";

const LazyOutsideBuildNotice = lazy(() =>
  import("./OutsideBuildNotice").then((module) => ({ default: module.OutsideBuildNotice })),
);

/** Shows the pop-up only to someone whose own AI is building in this project. */
export function OutsideBuildMount({ projectId }: { projectId: string | null }) {
  const { user } = useAuth();
  if (!projectId || !user?.user_id) return null;
  return <Mounted key={`${user.user_id}:${projectId}`} projectId={projectId} userId={user.user_id} />;
}

function Mounted({ projectId, userId }: { projectId: string; userId: string }) {
  const [progress] = useState(() => readProgress(userId, projectId));
  const [closed, setClosed] = useState(false);
  const { ai } = progress;
  if (closed || progress.step !== "build" || !progress.sent || !ai || ai === "lodge") return null;
  return (
    <Suspense fallback={null}>
      <LazyOutsideBuildNotice
        projectId={projectId}
        userId={userId}
        ai={ai}
        progress={progress}
        onClose={() => setClosed(true)}
      />
    </Suspense>
  );
}
