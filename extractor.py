"""Extract individual assets from composite AI-generated image sheets."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from PIL import Image


GENERATOR_PROMPT = """Create a single image sheet containing multiple separate illustration assets on a pure solid white background (#FFFFFF).

Requirements:
- Each asset must be a fully separate illustration. Assets must NOT touch or overlap each other.
- Leave generous empty white space (gutter) between every pair of assets — at least 8–10% of the canvas width between neighbors, including diagonally adjacent assets.
- Do NOT include any text labels, captions, age ranges, row titles, category headers, numbers, legends, or decorative chrome outside the illustrations.
- Small decorative elements (hearts, leaves, sparkles) must stay inside each asset's visual cluster, not in the gutter space.
- Use a clean flat white background with no texture, gradient, drop shadow on the sheet, watermark, or border around the canvas.
- Optional crop aid: draw a 4px solid magenta (#FF00FF) rectangular frame around each asset with ~16px padding between the frame and the illustration. The frame must not overlap the drawing. Use exactly #FF00FF, not purple or pink.
- Output one flat asset sheet only — not a collage, mockup, or device frame.

Layout: arrange assets in a loose grid with consistent spacing. All assets should be similar in visual weight unless instructed otherwise."""


@dataclass
class ExtractionParams:
    white_threshold: int = 245
    closing_radius: int = 6
    min_area_percent: float = 0.15
    padding: int = 8
    magenta_min_frames: int = 4
    frame_inset: int = 10


@dataclass
class ExtractedAsset:
    index: int
    bbox: tuple[int, int, int, int]
    image: Image.Image
    detection_method: str


def _load_image(image_bytes: bytes) -> np.ndarray:
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError("Could not decode image. Supported formats: PNG, JPG, WEBP.")
    return bgr


def _near_white_mask(bgr: np.ndarray, threshold: int) -> np.ndarray:
    """Return mask where True = near-white background pixel."""
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return (
        (rgb[:, :, 0] >= threshold)
        & (rgb[:, :, 1] >= threshold)
        & (rgb[:, :, 2] >= threshold)
    )


def _magenta_detect_mask(bgr: np.ndarray) -> np.ndarray:
    """Loose mask to find crop-guide frames drawn by the image generator."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array([130, 40, 80]), np.array([175, 255, 255]))

    b, g, r = cv2.split(bgr)
    rgb_magenta = (
        (r >= 140)
        & (b >= 140)
        & (g <= 170)
        & ((r.astype(np.int16) + b.astype(np.int16)) > (g.astype(np.int16) * 2 + 80))
    )
    return mask.astype(bool) | rgb_magenta


def _magenta_guide_mask(bgr: np.ndarray) -> np.ndarray:
    """Strict mask for vivid crop-guide lines only (not illustration purples)."""
    b, g, r = cv2.split(bgr)
    return (
        (r >= 190)
        & (b >= 190)
        & (g <= 120)
        & ((r.astype(np.int16) - g.astype(np.int16)) >= 100)
        & ((b.astype(np.int16) - g.astype(np.int16)) >= 100)
    )


def _border_connected_mask(candidate: np.ndarray) -> np.ndarray:
    """Return pixels in candidate that belong to components touching the image edge."""
    h, w = candidate.shape
    connected = np.zeros((h, w), dtype=bool)
    binary = candidate.astype(np.uint8) * 255
    if not binary.any():
        return connected

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    for label in range(1, num_labels):
        x, y, bw, bh, _ = stats[label]
        touches_border = x <= 0 or y <= 0 or (x + bw) >= w or (y + bh) >= h
        if touches_border:
            connected[labels == label] = True
    return connected


def _shrink_box(
    box: tuple[int, int, int, int],
    inset: int,
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    x1 = min(max(0, x1 + inset), width)
    y1 = min(max(0, y1 + inset), height)
    x2 = max(min(width, x2 - inset), x1 + 1)
    y2 = max(min(height, y2 - inset), y1 + 1)
    return (x1, y1, x2, y2)


def _boxes_are_uniform(boxes: list[tuple[int, int, int, int]]) -> bool:
    """Crop-guide grids use same-sized frames; reject uneven false positives."""
    if len(boxes) < 4:
        return False

    widths = [b[2] - b[0] for b in boxes]
    heights = [b[3] - b[1] for b in boxes]
    w_med = float(np.median(widths))
    h_med = float(np.median(heights))
    if w_med <= 0 or h_med <= 0:
        return False

    w_ok = sum(abs(w - w_med) <= w_med * 0.25 for w in widths) / len(widths)
    h_ok = sum(abs(h - h_med) <= h_med * 0.25 for h in heights) / len(heights)
    return w_ok >= 0.85 and h_ok >= 0.85


def _frame_dilate_kernel_size(width: int, height: int) -> int:
    """Scale dilation with image size so frame sides connect at any resolution."""
    base = int(min(width, height) / 120)
    size = max(9, min(31, base))
    return size if size % 2 == 1 else size + 1


def _detect_magenta_frames(bgr: np.ndarray, min_frames: int) -> list[tuple[int, int, int, int]]:
    mask = _magenta_detect_mask(bgr).astype(np.uint8) * 255
    if mask.sum() == 0:
        return []

    height, width = bgr.shape[:2]
    canvas_area = height * width
    min_area = max(900, int(canvas_area * 0.001))
    max_area = int(canvas_area * 0.20)
    detect_mask = _magenta_detect_mask(bgr)

    primary_kernel = _frame_dilate_kernel_size(width, height)
    kernel_sizes = []
    for size in (primary_kernel, 9, 15, 21, 27):
        if size not in kernel_sizes:
            kernel_sizes.append(size)

    for ksize in kernel_sizes:
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (ksize, ksize))
        dilated = cv2.dilate(mask, kernel, iterations=1)

        num_labels, _, stats, _ = cv2.connectedComponentsWithStats(dilated, connectivity=8)
        boxes: list[tuple[int, int, int, int]] = []

        for label in range(1, num_labels):
            x, y, w, h, area = stats[label]
            if area < min_area or area > max_area:
                continue
            aspect = w / max(h, 1)
            if aspect < 0.35 or aspect > 3.0:
                continue

            region = detect_mask[y : y + h, x : x + w]
            fill_ratio = float(region.sum()) / max(w * h, 1)
            if fill_ratio > 0.18:
                continue

            boxes.append((x, y, x + w, y + h))

        if len(boxes) >= min_frames and _boxes_are_uniform(boxes):
            return _sort_boxes_reading_order(boxes)

    return []


def _detect_blob_boxes(bgr: np.ndarray, params: ExtractionParams) -> list[tuple[int, int, int, int]]:
    near_white = _near_white_mask(bgr, params.white_threshold)
    magenta = _magenta_detect_mask(bgr)
    foreground = (~near_white & ~magenta).astype(np.uint8) * 255

    kernel_size = max(3, params.closing_radius * 2 + 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    closed = cv2.morphologyEx(foreground, cv2.MORPH_CLOSE, kernel)

    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)

    canvas_area = bgr.shape[0] * bgr.shape[1]
    min_area = max(100, int(canvas_area * (params.min_area_percent / 100.0)))

    boxes: list[tuple[int, int, int, int]] = []
    for label in range(1, num_labels):
        x, y, w, h, area = stats[label]
        if area < min_area:
            continue
        boxes.append((x, y, x + w, y + h))

    return _sort_boxes_reading_order(boxes)


def _sort_boxes_reading_order(boxes: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    if not boxes:
        return []

    heights = [b[3] - b[1] for b in boxes]
    median_h = float(np.median(heights)) if heights else 40.0
    row_tolerance = max(20.0, median_h * 0.45)

    def row_key(box: tuple[int, int, int, int]) -> tuple[float, int]:
        cy = (box[1] + box[3]) / 2.0
        return (round(cy / row_tolerance) * row_tolerance, box[0])

    return sorted(boxes, key=row_key)


def _apply_padding(
    box: tuple[int, int, int, int],
    width: int,
    height: int,
    padding: int,
) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    return (
        max(0, x1 - padding),
        max(0, y1 - padding),
        min(width, x2 + padding),
        min(height, y2 + padding),
    )


def _removable_background_mask(bgr: np.ndarray, white_threshold: int) -> np.ndarray:
    """Remove background without punching holes in internal light areas.

    Only near-white / guide pixels connected to the crop border are made transparent.
    Light details inside the illustration (e.g. white patterns on clothing) stay intact.
    """
    near_white = _near_white_mask(bgr, white_threshold)
    guide = _magenta_guide_mask(bgr)
    return _border_connected_mask(near_white) | _border_connected_mask(guide)


def _crop_transparent(
    bgr: np.ndarray,
    box: tuple[int, int, int, int],
    white_threshold: int,
) -> Image.Image:
    x1, y1, x2, y2 = box
    crop_bgr = bgr[y1:y2, x1:x2].copy()
    crop_rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)

    background = _removable_background_mask(crop_bgr, white_threshold)
    alpha = np.where(background, 0, 255).astype(np.uint8)
    rgba = np.dstack([crop_rgb, alpha])
    image = Image.fromarray(rgba, mode="RGBA")
    return _trim_transparent(image)


def _trim_transparent(image: Image.Image) -> Image.Image:
    if image.mode != "RGBA":
        image = image.convert("RGBA")

    alpha = np.array(image.split()[-1])
    ys, xs = np.where(alpha > 0)
    if len(xs) == 0 or len(ys) == 0:
        return image

    left, right = int(xs.min()), int(xs.max()) + 1
    top, bottom = int(ys.min()), int(ys.max()) + 1
    return image.crop((left, top, right, bottom))


def detect_boxes(bgr: np.ndarray, params: ExtractionParams) -> tuple[list[tuple[int, int, int, int]], str]:
    magenta_boxes = _detect_magenta_frames(bgr, params.magenta_min_frames)
    if magenta_boxes:
        return magenta_boxes, "magenta_frames"

    blob_boxes = _detect_blob_boxes(bgr, params)
    return blob_boxes, "blob_detection"


def extract_assets(image_bytes: bytes, params: ExtractionParams | None = None) -> dict[str, Any]:
    params = params or ExtractionParams()
    bgr = _load_image(image_bytes)
    height, width = bgr.shape[:2]

    boxes, method = detect_boxes(bgr, params)
    assets: list[ExtractedAsset] = []

    for idx, box in enumerate(boxes, start=1):
        if method == "magenta_frames":
            crop_box = _shrink_box(box, params.frame_inset, width, height)
        else:
            crop_box = _apply_padding(box, width, height, params.padding)
        cropped = _crop_transparent(bgr, crop_box, params.white_threshold)
        assets.append(
            ExtractedAsset(
                index=idx,
                bbox=crop_box,
                image=cropped,
                detection_method=method,
            )
        )

    return {
        "assets": assets,
        "count": len(assets),
        "detection_method": method,
        "source_size": {"width": width, "height": height},
        "warnings": _build_warnings(width, height, len(assets), method),
    }


def _build_warnings(width: int, height: int, count: int, method: str) -> list[str]:
    warnings: list[str] = []
    if width < 400 or height < 400:
        warnings.append(
            "The uploaded image is very small ({w}×{h}px). Upload the full composite "
            "sheet from your AI generator, not a single extracted asset.".format(w=width, h=height)
        )
    elif count == 1 and width * height < 500_000:
        warnings.append(
            "Only 1 asset was found. Make sure you upload the full multi-asset sheet, "
            "not an individual cropped PNG."
        )
    elif count <= 3 and method == "blob_detection" and width > 800 and height > 600:
        warnings.append(
            "Very few assets detected on a large image. Try adjusting Advanced settings "
            "(lower Min area % or Closing radius), or regenerate with magenta crop frames."
        )
    return warnings


def asset_to_png_bytes(asset: ExtractedAsset) -> bytes:
    buf = io.BytesIO()
    asset.image.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def assets_to_zip(assets: list[ExtractedAsset]) -> bytes:
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for asset in assets:
            filename = f"asset_{asset.index:02d}.png"
            zf.writestr(filename, asset_to_png_bytes(asset))
    return buf.getvalue()
