import { setWorkerUrl } from "maplibre-gl";
import workerSource from "virtual:lodge-map-worker";

// MapLibre selects classic workers for URLs ending in .cjs. The fragment keeps
// the blob fetchable while choosing the worker mode supported by opaque frames.
const workerUrl = URL.createObjectURL(new Blob([workerSource], { type: "text/javascript" }));
setWorkerUrl(`${workerUrl}#lodge-map.cjs`);
