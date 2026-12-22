"""Download the OpenCV Zoo face models used by photo verification.

    python scripts/download_face_models.py

YuNet (face detection, MIT licence) and SFace (face recognition, Apache-2.0) from
https://github.com/opencv/opencv_zoo. Files are checked against pinned SHA-256 hashes
(recorded when the models were first downloaded for this project).
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

DEST = Path(__file__).resolve().parents[1] / "models" / "face"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "face_recognition_sface_2021dec.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    for name, (url, sha) in MODELS.items():
        path = DEST / name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
            print(f"ok      {name}")
            continue
        print(f"fetch   {name}")
        data = urllib.request.urlopen(url, timeout=300).read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != sha:
            print(f"ERROR   {name}: sha256 {digest} does not match pinned {sha}", file=sys.stderr)
            return 1
        path.write_bytes(data)
    print(f"Models in {DEST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
