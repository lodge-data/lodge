import { LodgeLoadingScreen } from "./LodgeLoadingScreen";

/** App-boot wait, shown behind the auth gate before the shell can render. */
export function FullScreenLoader() {
  return <LodgeLoadingScreen />;
}
