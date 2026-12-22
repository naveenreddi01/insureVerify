"""Document forensics: technical signals that a file *may* have been edited.

Important: none of these signals proves manipulation. Legitimate documents are routinely
re-saved, compressed, scanned, or exported through editors. Each signal is reported with a
weight and a plain-language caveat, and the risk model only escalates to *manual
investigation* - it never labels a document fraudulent.
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

EDITING_SOFTWARE = re.compile(
    r"photoshop|gimp|paint\.net|pixelmator|affinity|canva|pdfescape|sejda|ilovepdf|smallpdf|"
    r"pdf\s*editor|foxit\s*phantom|nitro|inkscape|pdffiller|pdf-xchange\s*editor|lightroom|snapseed",
    re.IGNORECASE,
)


@dataclass
class ForensicSignal:
    code: str
    title: str
    detail: str
    weight: float  # 0..1 contribution to a document's tamper-risk score
    caveat: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _pdf_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    m = re.match(r"D:(\d{14})", raw)
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S") if m else None
    except ValueError:
        return None


def analyze_pdf(data: bytes) -> list[ForensicSignal]:
    import pymupdf as fitz

    signals: list[ForensicSignal] = []
    doc = fitz.open(stream=data, filetype="pdf")
    meta = doc.metadata or {}
    producer = f"{meta.get('producer', '')} {meta.get('creator', '')}".strip()
    if producer and EDITING_SOFTWARE.search(producer):
        signals.append(ForensicSignal(
            "PDF_EDITOR_SOFTWARE", "Produced or modified with editing software",
            f"PDF metadata lists '{producer}'.", 0.35,
            "Many people legitimately use these tools to merge, compress or annotate files.",
        ))

    created, modified = _pdf_date(meta.get("creationDate")), _pdf_date(meta.get("modDate"))
    if created and modified and (modified - created).days > 2:
        signals.append(ForensicSignal(
            "PDF_MODIFIED_AFTER_CREATION", "Modified well after creation",
            f"Created {created:%Y-%m-%d}, last modified {modified:%Y-%m-%d}.", 0.2,
            "Re-saving, signing or adding annotations also updates the modification date.",
        ))

    revisions = data.count(b"%%EOF")
    if revisions > 2:
        signals.append(ForensicSignal(
            "PDF_INCREMENTAL_UPDATES", "Multiple incremental revisions",
            f"The file contains {revisions} revision sections.", 0.15 + min(0.15, 0.03 * revisions),
            "Digital signatures and form filling legitimately add revisions.",
        ))

    for page in doc:
        fonts = {f[3] for f in page.get_fonts(full=True)}
        if len(fonts) > 8:
            signals.append(ForensicSignal(
                "PDF_FONT_MIXING", "Unusually many fonts on one page",
                f"Page {page.number + 1} uses {len(fonts)} distinct fonts.", 0.15,
                "Some billing systems and templates legitimately mix many fonts.",
            ))
            break
        # Text drawn on top of a full-page scan suggests overlaid edits.
        if page.get_images() and len(page.get_text("text").strip()) > 0:
            img_area = sum(r.width * r.height for img in page.get_images() for r in page.get_image_rects(img[0]))
            if img_area > 0.8 * page.rect.width * page.rect.height and len(page.get_text("words")) < 15:
                signals.append(ForensicSignal(
                    "PDF_TEXT_OVER_SCAN", "Small amount of live text over a scanned page",
                    f"Page {page.number + 1} is a scanned image with a few text objects placed over it.", 0.3,
                    "Searchable-PDF OCR layers and stamps can look similar; inspect the page visually.",
                ))
                break
    doc.close()
    return signals


def analyze_image(data: bytes) -> tuple[list[ForensicSignal], dict[str, Any]]:
    from PIL import ExifTags, Image, ImageChops

    signals: list[ForensicSignal] = []
    metrics: dict[str, Any] = {}
    img = Image.open(io.BytesIO(data))

    exif = {ExifTags.TAGS.get(k, k): v for k, v in (img.getexif() or {}).items()}
    software = str(exif.get("Software", ""))
    if software and EDITING_SOFTWARE.search(software):
        signals.append(ForensicSignal(
            "IMAGE_EDITOR_SOFTWARE", "Image saved by editing software",
            f"EXIF Software tag: '{software}'.", 0.3,
            "Cropping or brightness adjustment in an editor also sets this tag.",
        ))
    metrics["exif_present"] = bool(exif)

    # Error Level Analysis: regions recompressed differently stand out. Only meaningful for JPEG.
    if img.format == "JPEG":
        rgb = img.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, "JPEG", quality=90)
        diff = ImageChops.difference(rgb, Image.open(io.BytesIO(buf.getvalue())).convert("L").convert("RGB")).convert("L")
        try:
            import numpy as np

            arr = np.asarray(diff, dtype="float32")
            h, w = arr.shape
            bs = 32
            blocks = [arr[y:y + bs, x:x + bs].mean() for y in range(0, h - bs, bs) for x in range(0, w - bs, bs)]
            if blocks:
                mean, std = float(np.mean(blocks)), float(np.std(blocks))
                outliers = sum(1 for b in blocks if b > mean + 4 * std and b > 6)
                ratio = outliers / len(blocks)
                metrics.update(ela_mean=round(mean, 3), ela_std=round(std, 3), ela_outlier_ratio=round(ratio, 4))
                if 0.002 < ratio < 0.15 and outliers >= 3:
                    signals.append(ForensicSignal(
                        "IMAGE_ELA_ANOMALY", "Localised compression inconsistency",
                        f"{outliers} image regions show error levels far above the rest of the image (ELA).", 0.3,
                        "Text, sharp edges and screenshots pasted into photos can also produce this pattern.",
                    ))
        except ImportError:
            pass

    # Noise inconsistency across blocks (spliced regions often have different sensor noise).
    try:
        import cv2
        import numpy as np

        gray = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
        h, w = gray.shape
        bs = 64
        if h >= 2 * bs and w >= 2 * bs:
            noise = [cv2.Laplacian(gray[y:y + bs, x:x + bs], cv2.CV_64F).var()
                     for y in range(0, h - bs, bs) for x in range(0, w - bs, bs)]
            noise = [n for n in noise if n > 1]  # skip flat paper areas
            if len(noise) > 8:
                med = float(np.median(noise))
                spread = float(np.percentile(noise, 95) / max(np.percentile(noise, 5), 1e-6))
                metrics.update(noise_median=round(med, 2), noise_spread=round(spread, 2))
    except ImportError:
        pass

    return signals, metrics


def analyze_document(data: bytes, content_type: str) -> dict[str, Any]:
    """Return a JSON-serialisable forensic report for one document."""
    signals: list[ForensicSignal] = []
    metrics: dict[str, Any] = {}
    try:
        if content_type == "application/pdf":
            signals = analyze_pdf(data)
        elif content_type.startswith("image/"):
            signals, metrics = analyze_image(data)
    except Exception as exc:  # corrupt files etc. are a data-quality issue, not fraud
        log.warning("Forensic analysis failed: %s", exc)
        return {"analyzed": False, "error": str(exc), "signals": [], "tamper_risk": 0.0, "metrics": {}}

    # Combine weights as independent probabilities, capped below certainty.
    p_clean = 1.0
    for s in signals:
        p_clean *= 1 - s.weight
    return {
        "analyzed": True,
        "signals": [s.to_dict() for s in signals],
        "tamper_risk": round(min(0.95, 1 - p_clean), 3),
        "metrics": metrics,
    }
