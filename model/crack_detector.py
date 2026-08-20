#!/usr/bin/env python3
"""
Real-data crack detection baseline for RoadScan MVP.

This is a deliberately small, local model: no generated defects, no hidden API,
and no ground-truth leakage at inference time. It detects crack candidates by
enhancing dark linear structures, thresholding them, grouping connected pixels,
and exporting bounding boxes, masks, metrics, and annotated images.

Ground-truth files from CrackForest are used only for evaluation metrics.
"""

from __future__ import annotations

import argparse
import json
import math
import urllib.request
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "real_samples"
IMAGE_DIR = DATA_DIR / "images"
GT_DIR = DATA_DIR / "ground_truth"
RESULT_DIR = ROOT / "static" / "results"
MANIFEST_FILE = DATA_DIR / "manifest.json"
REAL_RUN_FILE = DATA_DIR / "real_inference.json"

CFD_BASE = "https://raw.githubusercontent.com/cuilimeng/CrackForest-dataset/master"
SAMPLE_IDS = ["001", "002", "003", "004", "005", "006"]


@dataclass
class Detection:
    id: str
    label: str
    confidence: float
    severity: float
    bbox: list[int]
    area_px: int
    length_px: int


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_dirs() -> None:
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    GT_DIR.mkdir(parents=True, exist_ok=True)
    RESULT_DIR.mkdir(parents=True, exist_ok=True)


def download_file(url: str, target: Path) -> None:
    if target.exists() and target.stat().st_size > 0:
        return
    request = urllib.request.Request(url, headers={"User-Agent": "roadscan-mvp"})
    with urllib.request.urlopen(request, timeout=30) as response:
        target.write_bytes(response.read())


def parse_seg(seg_path: Path) -> tuple[np.ndarray, tuple[int, int]]:
    """
    Parse CrackForest .seg files.

    The format stores run-length rows as:
    row col_start col_end ...
    after a short header. Values are one-based in the original files.
    """

    lines = seg_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    data_rows: list[list[int]] = []
    width = height = None
    in_data = False

    for line in lines:
        clean = line.strip()
        if not clean or clean.startswith("#"):
            continue
        lower = clean.lower()
        if lower.startswith("width "):
            width = int(clean.split()[1])
            continue
        if lower.startswith("height "):
            height = int(clean.split()[1])
            continue
        if lower == "data":
            in_data = True
            continue
        if not in_data:
            continue
        parts = clean.split()
        nums: list[int] = []
        for part in parts:
            try:
                nums.append(int(float(part)))
            except ValueError:
                nums = []
                break
        if not nums:
            continue
        data_rows.append(nums)

    if width is None or height is None:
        raise ValueError(f"Could not infer dimensions from {seg_path}")

    mask = np.zeros((height, width), dtype=bool)
    for nums in data_rows:
        if len(nums) < 4:
            continue
        label, row, start, end = nums[:4]
        if label != 1:
            continue
        if not (0 <= row < height):
            continue
        x1 = max(0, min(width - 1, start))
        x2 = max(0, min(width - 1, end))
        if x2 >= x1:
            mask[row, x1 : x2 + 1] = True

    return mask, (width, height)


def download_crackforest_subset(sample_ids: list[str] | None = None) -> dict[str, Any]:
    ensure_dirs()
    sample_ids = sample_ids or SAMPLE_IDS
    items = []

    for sample_id in sample_ids:
        image_file = IMAGE_DIR / f"{sample_id}.jpg"
        seg_file = GT_DIR / f"{sample_id}.seg"
        download_file(f"{CFD_BASE}/image/{sample_id}.jpg", image_file)
        download_file(f"{CFD_BASE}/seg/{sample_id}.seg", seg_file)

        with Image.open(image_file) as image:
            width, height = image.size
        items.append(
            {
                "id": sample_id,
                "image": str(image_file.relative_to(ROOT)),
                "ground_truth": str(seg_file.relative_to(ROOT)),
                "width": width,
                "height": height,
                "source": "CrackForest Dataset, GitHub cuilimeng/CrackForest-dataset",
                "license_note": "Non-commercial research dataset; used here as MVP demo sample.",
            }
        )

    manifest = {
        "dataset": "CrackForest Dataset",
        "downloaded_at": now_iso(),
        "source_url": "https://github.com/cuilimeng/CrackForest-dataset",
        "samples": items,
    }
    MANIFEST_FILE.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def percentile_threshold(values: np.ndarray, q: float) -> float:
    return float(np.percentile(values.reshape(-1), q))


def remove_small_components(mask: np.ndarray, min_area: int = 22) -> tuple[np.ndarray, list[dict[str, Any]]]:
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    cleaned = np.zeros_like(mask, dtype=bool)
    components: list[dict[str, Any]] = []

    for y in range(height):
        xs = np.where(mask[y] & ~visited[y])[0]
        for x0 in xs:
            if visited[y, x0]:
                continue
            queue: deque[tuple[int, int]] = deque([(x0, y)])
            visited[y, x0] = True
            pixels: list[tuple[int, int]] = []
            min_x = max_x = x0
            min_y = max_y = y

            while queue:
                x, yy = queue.popleft()
                pixels.append((x, yy))
                min_x = min(min_x, x)
                max_x = max(max_x, x)
                min_y = min(min_y, yy)
                max_y = max(max_y, yy)

                for ny in range(max(0, yy - 1), min(height, yy + 2)):
                    for nx in range(max(0, x - 1), min(width, x + 2)):
                        if not visited[ny, nx] and mask[ny, nx]:
                            visited[ny, nx] = True
                            queue.append((nx, ny))

            area = len(pixels)
            box_w = max_x - min_x + 1
            box_h = max_y - min_y + 1
            slenderness = max(box_w, box_h) / max(1, min(box_w, box_h))
            if area >= min_area and (slenderness >= 1.8 or area >= 90):
                for px, py in pixels:
                    cleaned[py, px] = True
                components.append(
                    {
                        "bbox": [int(min_x), int(min_y), int(max_x), int(max_y)],
                        "area": int(area),
                        "length": int(max(box_w, box_h)),
                        "slenderness": round(float(slenderness), 2),
                    }
                )

    return cleaned, components


def detect_cracks(image: Image.Image) -> tuple[np.ndarray, list[Detection], dict[str, Any]]:
    gray = ImageOps.grayscale(image)
    small_blur = gray.filter(ImageFilter.GaussianBlur(radius=0.65))
    background = gray.filter(ImageFilter.GaussianBlur(radius=7.0))

    gray_np = np.asarray(small_blur).astype(np.float32)
    bg_np = np.asarray(background).astype(np.float32)
    dark_line_response = np.clip(bg_np - gray_np, 0, 255)

    # The threshold is adaptive per frame. Real crack images vary strongly in
    # lighting; a fixed value is brittle for a field prototype.
    threshold = max(9.0, percentile_threshold(dark_line_response, 94.2))
    initial_mask = dark_line_response >= threshold

    cleaned_mask, components = remove_small_components(initial_mask, min_area=24)
    total_pixels = cleaned_mask.size
    detections: list[Detection] = []

    for index, comp in enumerate(sorted(components, key=lambda item: item["area"], reverse=True)[:18], 1):
        area = comp["area"]
        length = comp["length"]
        severity = min(1.0, 0.18 + math.sqrt(area / max(total_pixels, 1)) * 8.0 + min(length / 640, 0.32))
        confidence = min(0.96, 0.42 + comp["slenderness"] * 0.045 + min(area / 600, 0.24))
        detections.append(
            Detection(
                id=f"crack-{index:02d}",
                label="crack_candidate",
                confidence=round(float(confidence), 3),
                severity=round(float(severity), 3),
                bbox=comp["bbox"],
                area_px=int(area),
                length_px=int(length),
            )
        )

    debug = {
        "threshold": round(float(threshold), 3),
        "candidate_pixels": int(cleaned_mask.sum()),
        "components": len(components),
    }
    return cleaned_mask, detections, debug


def resize_mask(mask: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    image = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
    image = image.resize(size, Image.Resampling.NEAREST)
    return np.asarray(image) > 0


def evaluate(pred_mask: np.ndarray, gt_mask: np.ndarray) -> dict[str, float]:
    if pred_mask.shape != gt_mask.shape:
        gt_mask = resize_mask(gt_mask, (pred_mask.shape[1], pred_mask.shape[0]))

    tp = int(np.logical_and(pred_mask, gt_mask).sum())
    fp = int(np.logical_and(pred_mask, ~gt_mask).sum())
    fn = int(np.logical_and(~pred_mask, gt_mask).sum())
    union = int(np.logical_or(pred_mask, gt_mask).sum())
    precision = tp / max(tp + fp, 1)
    recall = tp / max(tp + fn, 1)
    f1 = 2 * precision * recall / max(precision + recall, 1e-9)
    iou = tp / max(union, 1)

    return {
        "precision": round(float(precision), 4),
        "recall": round(float(recall), 4),
        "f1": round(float(f1), 4),
        "iou": round(float(iou), 4),
        "tp_px": tp,
        "fp_px": fp,
        "fn_px": fn,
    }


def draw_annotation(
    image: Image.Image,
    pred_mask: np.ndarray,
    detections: list[Detection],
    gt_mask: np.ndarray | None,
    target: Path,
) -> None:
    annotated = image.convert("RGBA")
    overlay = Image.new("RGBA", annotated.size, (0, 0, 0, 0))
    overlay_np = np.asarray(overlay).copy()

    pred_resized = resize_mask(pred_mask, annotated.size)
    overlay_np[pred_resized] = [226, 77, 55, 120]
    if gt_mask is not None:
        gt_resized = resize_mask(gt_mask, annotated.size)
        gt_only = np.logical_and(gt_resized, ~pred_resized)
        overlay_np[gt_only] = [46, 125, 91, 80]

    overlay = Image.fromarray(overlay_np, mode="RGBA")
    annotated = Image.alpha_composite(annotated, overlay)
    draw = ImageDraw.Draw(annotated)

    for detection in detections:
        x1, y1, x2, y2 = detection.bbox
        draw.rectangle([x1, y1, x2, y2], outline=(226, 77, 55, 255), width=3)
        label = f"{detection.label} {detection.confidence:.2f}"
        draw.rectangle([x1, max(0, y1 - 18), x1 + 158, y1], fill=(226, 77, 55, 230))
        draw.text((x1 + 4, max(0, y1 - 16)), label, fill=(255, 255, 255, 255))

    annotated.convert("RGB").save(target, quality=92)


def infer_sample(sample_id: str) -> dict[str, Any]:
    ensure_dirs()
    image_path = IMAGE_DIR / f"{sample_id}.jpg"
    seg_path = GT_DIR / f"{sample_id}.seg"
    if not image_path.exists() or not seg_path.exists():
        download_crackforest_subset([sample_id])

    image = Image.open(image_path).convert("RGB")
    pred_mask, detections, debug = detect_cracks(image)
    gt_mask, _ = parse_seg(seg_path)
    metrics = evaluate(pred_mask, gt_mask)

    mask_path = RESULT_DIR / f"{sample_id}_mask.png"
    ann_path = RESULT_DIR / f"{sample_id}_annotated.jpg"
    Image.fromarray((pred_mask.astype(np.uint8) * 255), mode="L").save(mask_path)
    draw_annotation(image, pred_mask, detections, gt_mask, ann_path)

    result = {
        "id": sample_id,
        "source_dataset": "CrackForest Dataset",
        "source_url": "https://github.com/cuilimeng/CrackForest-dataset",
        "image_url": f"/data/real_samples/images/{sample_id}.jpg",
        "ground_truth_url": f"/data/real_samples/ground_truth/{sample_id}.seg",
        "annotated_url": f"/static/results/{sample_id}_annotated.jpg",
        "mask_url": f"/static/results/{sample_id}_mask.png",
        "width": image.width,
        "height": image.height,
        "detections": [d.__dict__ for d in detections],
        "summary": {
            "detections_total": len(detections),
            "max_confidence": max((d.confidence for d in detections), default=0),
            "max_severity": max((d.severity for d in detections), default=0),
            "mask_pixels": int(pred_mask.sum()),
            "inferred_at": now_iso(),
        },
        "metrics_against_ground_truth": metrics,
        "model": {
            "name": "RoadScan Crack Baseline v1",
            "type": "classical computer vision baseline",
            "input": "RGB road pavement image",
            "output": "crack candidate mask + bounding boxes",
            "notes": "Ground truth is used for evaluation only, not for inference.",
        },
        "debug": debug,
    }
    return result


def run_batch(sample_ids: list[str] | None = None) -> dict[str, Any]:
    ensure_dirs()
    sample_ids = sample_ids or SAMPLE_IDS
    manifest = download_crackforest_subset(sample_ids)
    samples = [infer_sample(sample_id) for sample_id in sample_ids]

    metrics = [item["metrics_against_ground_truth"] for item in samples]
    aggregate = {
        "mean_precision": round(float(np.mean([m["precision"] for m in metrics])), 4),
        "mean_recall": round(float(np.mean([m["recall"] for m in metrics])), 4),
        "mean_f1": round(float(np.mean([m["f1"] for m in metrics])), 4),
        "mean_iou": round(float(np.mean([m["iou"] for m in metrics])), 4),
        "detections_total": int(sum(item["summary"]["detections_total"] for item in samples)),
    }

    run = {
        "run_id": f"real-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "created_at": now_iso(),
        "manifest": manifest,
        "samples": samples,
        "aggregate": aggregate,
    }
    REAL_RUN_FILE.write_text(json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return run


def main() -> None:
    parser = argparse.ArgumentParser(description="Run RoadScan crack baseline on real CrackForest images.")
    parser.add_argument("--download", action="store_true", help="Download real sample images only.")
    parser.add_argument("--sample", help="Run one sample id, e.g. 001.")
    parser.add_argument("--batch", action="store_true", help="Run the default sample batch.")
    args = parser.parse_args()

    if args.download:
        print(json.dumps(download_crackforest_subset(), ensure_ascii=False, indent=2))
        return

    if args.sample:
        print(json.dumps(infer_sample(args.sample), ensure_ascii=False, indent=2))
        return

    print(json.dumps(run_batch(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
