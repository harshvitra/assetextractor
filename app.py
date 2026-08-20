"""Flask server for the Asset Sheet Extractor."""

from __future__ import annotations

import base64
import io
import uuid
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file

from extractor import (
    GENERATOR_PROMPT,
    ExtractionParams,
    extract_assets,
    assets_to_zip,
    asset_to_png_bytes,
)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024

SESSIONS: dict[str, dict] = {}


def _parse_params(form) -> ExtractionParams:
    return ExtractionParams(
        white_threshold=int(form.get("white_threshold", 245)),
        closing_radius=int(form.get("closing_radius", 6)),
        min_area_percent=float(form.get("min_area_percent", 0.15)),
        padding=int(form.get("padding", 8)),
        magenta_min_frames=int(form.get("magenta_min_frames", 2)),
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

    session_id = str(uuid.uuid4())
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

    SESSIONS[session_id] = {
        "assets": result["assets"],
        "zip_bytes": assets_to_zip(result["assets"]),
    }

    return jsonify(
        {
            "session_id": session_id,
            "count": result["count"],
            "detection_method": result["detection_method"],
            "source_size": result["source_size"],
            "warnings": result.get("warnings", []),
            "assets": previews,
        }
    )


@app.route("/download.zip")
def download_zip():
    session_id = request.args.get("session_id")
    if not session_id or session_id not in SESSIONS:
        return jsonify({"error": "Invalid or expired session."}), 404

    zip_bytes = SESSIONS[session_id]["zip_bytes"]
    return send_file(
        io.BytesIO(zip_bytes),
        mimetype="application/zip",
        as_attachment=True,
        download_name="assets.zip",
    )


@app.route("/download/<int:index>")
def download_asset(index: int):
    session_id = request.args.get("session_id")
    if not session_id or session_id not in SESSIONS:
        return jsonify({"error": "Invalid or expired session."}), 404

    assets = SESSIONS[session_id]["assets"]
    asset = next((a for a in assets if a.index == index), None)
    if asset is None:
        return jsonify({"error": "Asset not found."}), 404

    return send_file(
        io.BytesIO(asset_to_png_bytes(asset)),
        mimetype="image/png",
        as_attachment=True,
        download_name=f"asset_{index:02d}.png",
    )


if __name__ == "__main__":
    Path("templates").mkdir(exist_ok=True)
    Path("static").mkdir(exist_ok=True)
    # Port 5000 is used by macOS AirPlay Receiver and returns HTTP 403 in browsers.
    port = 5050
    print(f"Open http://127.0.0.1:{port} in your browser")
    app.run(debug=True, host="127.0.0.1", port=port)
