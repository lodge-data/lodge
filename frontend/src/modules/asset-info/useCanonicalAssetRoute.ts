import { useEffect, useRef } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { seedAssetFetch } from "./useAssetFetch";

type AssetRoute = "entities" | "documents" | "files" | "tables";

/** Give a tab the ID of the asset visible in its selected branch.
 *
 * When the caller passes `readPathFor` (a stable function naming the path that
 * reads an asset by id) and the read that answered, that answer is cached under
 * the visible id's path first, so the moved page paints at once instead of
 * reading the same record again before it shows anything. */
export function useCanonicalAssetRoute(
  kind: AssetRoute,
  projectId: string | undefined,
  requestedId: string | undefined,
  loadedId: string | undefined,
  readPathFor?: (assetId: string) => string,
  loadedData?: unknown,
) {
  const navigate = useNavigate();
  const { search, hash } = useLocation();
  // Read at redirect time only: a refetch of the same answer must not
  // re-run the redirect.
  const loadedDataRef = useRef(loadedData);
  loadedDataRef.current = loadedData;
  useEffect(() => {
    if (!projectId || !requestedId || !loadedId || loadedId === requestedId)
      return;
    if (readPathFor && loadedDataRef.current !== undefined)
      seedAssetFetch(readPathFor(loadedId), loadedDataRef.current);
    navigate(`/projects/${projectId}/${kind}/${loadedId}${search}${hash}`, {
      replace: true,
    });
  }, [hash, kind, loadedId, navigate, projectId, readPathFor, requestedId, search]);
}
