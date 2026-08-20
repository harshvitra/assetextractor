"""Flask server for the Asset Sheet Extractor."""

from __future__ import annotations

import base64
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from extractor import (
    GENERATOR_PROMPT,
    ExtractionParams,
    extract_assets,
    asset_to_png_bytes,
)

ROOT = Path(__file__).resolve().parent

app = Flask(
    __name__,
    template_folder=str(ROOT / "templates"),
    static_folder=str(ROOT / "static"),
)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024


def _parse_params(form) -> ExtractionParams:
    return ExtractionParams(
        white_threshold=int(form.get("white_threshold", 245)),
        closing_radius=int(form.get("closing_radius", 6)),
        min_area_percent=float(form.get("min_area_percent", 0.15)),
        padding=int(form.get("padding", 8)),
        magenta_min_frames=int(form.get("magenta_min_frames", 4)),
    )


@app.route("/")
def index():
    return render_template("index.html", generator_prompt=GENERATOR_PROMPT)


@app.route("/extract", methods=["POST"])
def extract():
    if "image" not in request.files:
        return jsonify({"error": "No image uploaded."}), 400

    file = request.files["image"]
    if not file.filename:
        return jsonify({"error": "Empty filename."}), 400

    image_bytes = file.read()
    if not image_bytes:
        return jsonify({"error": "Uploaded file is empty."}), 400

    params = _parse_params(request.form)

    try:
        result = extract_assets(image_bytes, params)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    previews = []

    for asset in result["assets"]:
        png_bytes = asset_to_png_bytes(asset)
        previews.append(
            {
                "index": asset.index,
                "filename": f"asset_{asset.index:02d}.png",
                "bbox": {
                    "x": int(asset.bbox[0]),
                    "y": int(asset.bbox[1]),
                    "width": int(asset.bbox[2] - asset.bbox[0]),
                    "height": int(asset.bbox[3] - asset.bbox[1]),
                },
                "size": {
                    "width": asset.image.width,
                    "height": asset.image.height,
                },
                "preview": "data:image/png;base64,"
                + base64.b64encode(png_bytes).decode("ascii"),
            }
        )

    return jsonify(
        {
            "count": result["count"],
            "detection_method": result["detection_method"],
            "source_size": result["source_size"],
            "warnings": result.get("warnings", []),
            "assets": previews,
        }
    )


if __name__ == "__main__":
    import os

    Path("templates").mkdir(exist_ok=True)
    Path("static").mkdir(exist_ok=True)
    # Local dev only. On Render, use: gunicorn app:app --bind 0.0.0.0:$PORT
    port = int(os.environ.get("PORT", 5050))
    host = os.environ.get("HOST", "127.0.0.1")
    print(f"Open http://{host}:{port} in your browser")
    app.run(debug=True, host=host, port=port)
