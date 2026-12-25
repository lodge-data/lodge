"""The starter source for a new video events model: a small working model that follows the contract.

It segments a video into fixed windows and, when evaluated, scores those windows against labelled
events in a context table. It shows how an entrypoint reads the run manifest, reports progress,
and writes each output, so a developer replaces the logic and keeps the plumbing.
"""

from __future__ import annotations

MANIFEST = """{
  "schema_version": 1,
  "entrypoint": ["python", "predict.py"],
  "entrypoints": {"evaluate": ["python", "evaluate.py"]},
  "inputs": {"prediction": "video", "evaluation": "video", "context": "datatable"},
  "outputs": {"predictions": {"format": "parquet"}, "metrics": {"format": "json"}}
}
"""

CARD = """# Fixed-window segmenter

Splits a video into fixed windows and reports each window as one event. It is the starting point
for a model: replace `segment()` in `common.py` with real detection.

## How to run it

Start a batch prediction run on an approved version with a project video. Pass `window_seconds`
(default 10) in the run parameters to change the window length.

## Inputs and outputs

- Input: a project video. An evaluation run also takes a context table with the labelled events
  (`start_seconds`, `end_seconds`).
- Output: a table with `start_seconds`, `end_seconds` and `label` for each event found.

## Evaluation

An evaluation run reports `events_found`, `events_labelled` and `recall`, the share of labelled
events that overlap a found event.

## Known failure modes

Windows ignore the content of the video, so this model finds events only by coincidence.
"""

COMMON = '''"""Shared plumbing: read the run manifest, report progress, find inputs."""

import json
import sys


def load_manifest(argv):
    """The run manifest and output directory the runner passed on the command line."""
    args = dict(zip(argv[1::2], argv[2::2]))
    with open(args["--manifest"], encoding="utf-8") as handle:
        return json.load(handle), args["--out"]


def input_path(manifest, role):
    """The local path of the input bound to `role`, or None when the run did not bind it."""
    for item in manifest["inputs"]:
        if item["role"] == role:
            return item["path"]
    return None


def input_duration(manifest, role):
    for item in manifest["inputs"]:
        if item["role"] == role:
            return float(item.get("duration_seconds") or 0.0)
    return 0.0


def progress(message, percent):
    """One JSON line on stdout is a progress report Lodge shows beside the run."""
    print(json.dumps({"message": message, "percent": percent}), flush=True)


def segment(duration_seconds, window_seconds):
    """The events found in a video: one per window. Replace this with real detection."""
    events = []
    start = 0.0
    while start < duration_seconds:
        end = min(start + window_seconds, duration_seconds)
        events.append({"start_seconds": start, "end_seconds": end, "label": "segment"})
        start = end
    return events


def window_seconds(manifest):
    value = (manifest.get("parameters") or {}).get("window_seconds", 10)
    if not isinstance(value, (int, float)) or value <= 0:
        sys.exit("window_seconds must be a positive number")
    return float(value)
'''

PREDICT = """import os
import sys

import pyarrow as pa
import pyarrow.parquet as pq

from common import input_duration, load_manifest, progress, segment, window_seconds

manifest, out_dir = load_manifest(sys.argv)
progress("segmenting the video", 10)
events = segment(input_duration(manifest, "prediction"), window_seconds(manifest))
table = pa.table(
    {
        "start_seconds": pa.array([e["start_seconds"] for e in events], pa.float64()),
        "end_seconds": pa.array([e["end_seconds"] for e in events], pa.float64()),
        "label": pa.array([e["label"] for e in events], pa.string()),
    }
)
pq.write_table(table, os.path.join(out_dir, "predictions.parquet"))
progress("wrote predictions", 100)
"""

EVALUATE = """import json
import os
import sys

import pyarrow.parquet as pq

from common import input_duration, input_path, load_manifest, progress, segment, window_seconds

manifest, out_dir = load_manifest(sys.argv)
labels_path = input_path(manifest, "context")
if labels_path is None:
    sys.exit("evaluation needs a context table of labelled events")
progress("scoring against the labelled events", 10)
labelled = pq.read_table(labels_path, columns=["start_seconds", "end_seconds"]).to_pylist()
found = segment(input_duration(manifest, "evaluation"), window_seconds(manifest))
hits = sum(
    any(
        f["start_seconds"] < event["end_seconds"] and event["start_seconds"] < f["end_seconds"]
        for f in found
    )
    for event in labelled
)
metrics = {
    "events_found": len(found),
    "events_labelled": len(labelled),
    "recall": hits / len(labelled) if labelled else 0.0,
}
with open(os.path.join(out_dir, "metrics.json"), "w", encoding="utf-8") as handle:
    json.dump(metrics, handle)
progress("wrote metrics", 100)
"""

FILES: dict[str, str] = {
    "lodge-model.json": MANIFEST,
    "MODEL_CARD.md": CARD,
    "common.py": COMMON,
    "predict.py": PREDICT,
    "evaluate.py": EVALUATE,
}

__all__ = ["FILES"]
