"""OpenCV image clean-up before OCR: grayscale, denoise, adaptive threshold, deskew."""
from __future__ import annotations

from PIL import Image


def clean_for_ocr(img: Image.Image) -> Image.Image:
    try:
        import cv2
        import numpy as np
    except ImportError:
        return img.convert("L")

    arr = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    arr = cv2.fastNlMeansDenoising(arr, h=10)
    arr = cv2.adaptiveThreshold(arr, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 15)

    coords = np.column_stack(np.where(arr < 128))
    if len(coords) > 100:
        angle = cv2.minAreaRect(coords.astype("float32"))[-1]
        angle = -(90 + angle) if angle < -45 else -angle
        if 0.3 < abs(angle) < 15:
            h, w = arr.shape
            m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
            arr = cv2.warpAffine(arr, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(arr)
