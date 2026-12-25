import { createContext, useContext } from "react";

export interface CreateActivity {
  id: string;
  name: string;
  state: "creating" | "created" | "failed";
  error?: string;
  open?: () => void;
}

export type OpenCreated = () => void | Promise<void>;
export type StartCreate = (
  name: string,
  run: () => Promise<OpenCreated | void>,
) => void;
export const CreateContext = createContext<StartCreate | null>(null);

export function useLibraryCreateActivity(): StartCreate {
  const start = useContext(CreateContext);
  if (!start)
    throw new Error("Library create activity requires the workspace provider");
  return start;
}
