#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "accelerate>=1.12,<2",
#   "numpy>=1.26,<3",
#   "pillow>=11,<13",
#   "torch>=2.9,<3",
#   "torchvision>=0.24,<1",
#   "transformers>=5.1,<6",
# ]
# ///
"""Lift open-vocabulary image masks into exact source-scan triangle IDs."""

from __future__ import annotations

import argparse
import difflib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import torch
from PIL import Image, ImageColor, ImageDraw
from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor, Sam2Model

DETECTOR_ID = "IDEA-Research/grounding-dino-tiny"
DETECTOR_REVISION = "a2bb814dd30d776dcf7e30523b00659f4f141c71"
SEGMENTER_ID = "facebook/sam2.1-hiera-small"
SEGMENTER_REVISION = "ee5bba1d82bb8749febdf90f45e84b687142ba03"
DEFAULT_LABELS = (
    "kitchen cabinet",
    "countertop",
    "kitchen island",
    "refrigerator",
    "oven",
    "stove",
    "dishwasher",
    "sink",
    "dining table",
    "chair",
    "door",
    "window",
)
COLORS = (
    "#22c55e",
    "#3b82f6",
    "#eab308",
    "#ef4444",
    "#a855f7",
    "#06b6d4",
    "#f97316",
    "#ec4899",
)


def _device() -> str:
    return "cuda" if torch.cuda.is_available() else "cpu"


def _face_ids(path: Path) -> np.ndarray:
    encoded = np.asarray(Image.open(path).convert("RGB"), dtype=np.uint32)
    identifiers = encoded[:, :, 0] | (encoded[:, :, 1] << 8) | (encoded[:, :, 2] << 16)
    return identifiers.astype(np.int64) - 1


def _face_ranges(indices: set[int]) -> list[list[int]]:
    ordered = sorted(index for index in indices if index >= 0)
    if not ordered:
        return []
    ranges: list[list[int]] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value != previous + 1:
            ranges.append([start, previous])
            start = value
        previous = value
    ranges.append([start, previous])
    return ranges


def _detect(
    image: Image.Image,
    *,
    model: Any,
    processor: Any,
    labels: tuple[str, ...],
    device: str,
    threshold: float,
) -> list[dict[str, Any]]:
    inputs = processor(images=image, text=[list(labels)], return_tensors="pt").to(device)
    with torch.inference_mode():
        outputs = model(**inputs)
    result = processor.post_process_grounded_object_detection(
        outputs,
        inputs.input_ids,
        threshold=threshold,
        text_threshold=threshold,
        target_sizes=[image.size[::-1]],
    )[0]
    result_labels = result.get("text_labels", result["labels"])
    detections = [
        {
            "label": max(
                labels,
                key=lambda candidate: difflib.SequenceMatcher(None, str(label), candidate).ratio(),
            ),
            "raw_label": str(label),
            "score": float(score),
            "box": [float(value) for value in box],
        }
        for box, score, label in zip(result["boxes"], result["scores"], result_labels, strict=True)
    ]
    return detections


def _segment(
    image: Image.Image,
    boxes: list[list[float]],
    *,
    model: Any,
    processor: Any,
    device: str,
) -> np.ndarray:
    if not boxes:
        return np.zeros((0, image.height, image.width), dtype=bool)
    inputs = processor(images=image, input_boxes=[boxes], return_tensors="pt").to(device)
    with torch.inference_mode():
        outputs = model(**inputs, multimask_output=False)
    masks = processor.post_process_masks(outputs.pred_masks.cpu(), inputs["original_sizes"])[0]
    return masks[:, 0].numpy() > 0


def _overlay(
    image: Image.Image,
    detections: list[dict[str, Any]],
    masks: np.ndarray,
) -> Image.Image:
    result = image.convert("RGBA")
    pixels = np.asarray(result).copy()
    draw = ImageDraw.Draw(result)
    for index, (detection, mask) in enumerate(zip(detections, masks, strict=True)):
        color = ImageColor.getrgb(COLORS[index % len(COLORS)])
        pixels[mask, :3] = (
            pixels[mask, :3].astype(float) * 0.55 + np.asarray(color) * 0.45
        ).astype(np.uint8)
    result = Image.fromarray(pixels)
    draw = ImageDraw.Draw(result)
    for index, detection in enumerate(detections):
        color = COLORS[index % len(COLORS)]
        box = detection["box"]
        draw.rectangle(box, outline=color, width=3)
        draw.text(
            (box[0] + 4, box[1] + 4),
            f"{detection['label']} {detection['score']:.2f}",
            fill=color,
            stroke_fill="black",
            stroke_width=2,
        )
    return result.convert("RGB")


def segment_views(
    trace_dir: Path,
    *,
    labels: tuple[str, ...],
    threshold: float,
    mode: str,
) -> dict[str, Any]:
    manifest_path = trace_dir / "trace-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    device = _device()
    detector_processor = AutoProcessor.from_pretrained(DETECTOR_ID, revision=DETECTOR_REVISION)
    detector = AutoModelForZeroShotObjectDetection.from_pretrained(
        DETECTOR_ID, revision=DETECTOR_REVISION
    )
    detector.to(device).eval()
    views = [
        view
        for view in manifest["source_views"]
        if mode == "all" or view.get("mode", "orbit") == mode
    ]
    if not views:
        raise ValueError(f"trace manifest contains no {mode!r} source views")
    view_detections: list[list[dict[str, Any]]] = []
    for view in views:
        image = Image.open(trace_dir / view["path"]).convert("RGB")
        view_detections.append(
            _detect(
                image,
                model=detector,
                processor=detector_processor,
                labels=labels,
                device=device,
                threshold=threshold,
            )
        )
    del detector
    if device == "cuda":
        torch.cuda.empty_cache()

    segmenter_processor = AutoProcessor.from_pretrained(SEGMENTER_ID, revision=SEGMENTER_REVISION)
    segmenter = Sam2Model.from_pretrained(SEGMENTER_ID, revision=SEGMENTER_REVISION)
    segmenter.to(device).eval()
    faces_by_label: dict[str, set[int]] = defaultdict(set)
    detections_out: list[dict[str, Any]] = []
    for view_index, (view, detections) in enumerate(zip(views, view_detections, strict=True)):
        image = Image.open(trace_dir / view["path"]).convert("RGB")
        masks = _segment(
            image,
            [detection["box"] for detection in detections],
            model=segmenter,
            processor=segmenter_processor,
            device=device,
        )
        face_ids = _face_ids(trace_dir / view["face_id_path"])
        for detection, mask in zip(detections, masks, strict=True):
            identifiers = np.unique(face_ids[mask & (face_ids >= 0)])
            detection["selected_source_faces"] = int(len(identifiers))
            identifier_set = set(map(int, identifiers))
            detection["selected_face_ranges"] = _face_ranges(identifier_set)
            faces_by_label[detection["label"]].update(identifier_set)
        overlay_path = f"segmentation-view-{view_index:02d}.png"
        _overlay(image, detections, masks).save(trace_dir / overlay_path)
        detections_out.append(
            {"source_view": view["path"], "overlay": overlay_path, "items": detections}
        )

    output = {
        "detector": DETECTOR_ID,
        "detector_revision": DETECTOR_REVISION,
        "segmenter": SEGMENTER_ID,
        "segmenter_revision": SEGMENTER_REVISION,
        "device": device,
        "threshold": threshold,
        "view_mode": mode,
        "labels": list(labels),
        "views": detections_out,
        "entities": [
            {
                "label": label,
                "selected_source_faces": len(indices),
                "selected_face_ranges": _face_ranges(indices),
            }
            for label, indices in sorted(faces_by_label.items())
        ],
    }
    (trace_dir / "semantic-trace.json").write_text(json.dumps(output, indent=2))
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace_dir", type=Path)
    parser.add_argument("--label", action="append", dest="labels")
    parser.add_argument("--threshold", type=float, default=0.22)
    parser.add_argument("--view-mode", choices=("all", "orbit", "interior"), default="interior")
    args = parser.parse_args()
    labels = tuple(args.labels) if args.labels else DEFAULT_LABELS
    output = segment_views(
        args.trace_dir,
        labels=labels,
        threshold=args.threshold,
        mode=args.view_mode,
    )
    print(
        json.dumps(
            {
                "device": output["device"],
                "views": len(output["views"]),
                "detections": sum(len(view["items"]) for view in output["views"]),
                "entities": len(output["entities"]),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
