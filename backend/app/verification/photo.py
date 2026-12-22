"""Photo verification: compare the face on an identity document with a submitted photograph.

Design constraints (see README "Biometric data handling"):
* 1:1 verification only, for a consenting customer. No 1:N search, no identification.
* No inference of age, gender, ethnicity, emotion or any other attribute.
* Face embeddings exist only in memory for the duration of the comparison and are never stored.
* Similarity is evidence for a human reviewer, never proof of identity.

Provider: OpenCV YuNet (detection) + SFace (recognition). Default threshold 0.363 (cosine) is
the operating point published by OpenCV for SFace on the LFW benchmark; scores within a
configurable margin of the threshold are reported as INCONCLUSIVE.
"""
from __future__ import annotations

import io
import logging
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import Any

import numpy as np

from app.core.config import get_settings
from app.models.enums import PhotoOutcome

log = logging.getLogger(__name__)

STANDARD_LIMITATIONS = [
    "A similarity score indicates visual resemblance; it does not establish identity.",
    "The decision threshold comes from the provider's published benchmark (frontal web photos), not from "
    "identity-card reproductions. Error rates for this document population have not been measured locally.",
    "Accuracy decreases with age gap between the ID photo and the current photo, low resolution, print or "
    "scan artefacts, pose, lighting, glasses or other occlusion.",
    "No liveness / presentation-attack detection is performed: a photo of a photo is not detected.",
]


@dataclass
class DetectedFace:
    box: tuple[int, int, int, int]  # x, y, w, h in source-image pixels
    score: float
    landmarks: list[float] = field(default_factory=list)  # 5 points (x,y) for alignment
    source: str = ""  # e.g. "page 1" / "embedded image 2" / "image"

    def public(self) -> dict[str, Any]:
        return {"box": list(self.box), "detection_score": round(self.score, 3), "source": self.source}


@dataclass
class FaceQuality:
    face_width: int
    face_height: int
    sharpness: float  # variance of Laplacian on the face crop
    brightness: float  # mean grey level 0..255
    issues: list[str]
    usable: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ============================================================================ image loading
def load_candidate_images(data: bytes, content_type: str) -> list[tuple[str, np.ndarray]]:
    """Return BGR images to search for faces: the image itself, or for PDFs every page render
    plus every embedded raster image (ID cards are often a photo embedded in a PDF)."""
    import cv2
    from PIL import Image, ImageOps

    out: list[tuple[str, np.ndarray]] = []
    if content_type == "application/pdf":
        import pymupdf

        doc = pymupdf.open(stream=data, filetype="pdf")
        for page in doc:
            pix = page.get_pixmap(dpi=200)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            out.append((f"page {page.number + 1}", cv2.cvtColor(arr, cv2.COLOR_RGB2BGR if pix.n == 3 else cv2.COLOR_RGBA2BGR)))
            for i, img in enumerate(page.get_images(full=True), start=1):
                try:
                    raw = doc.extract_image(img[0])["image"]
                    pil = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
                    out.append((f"page {page.number + 1}, embedded image {i}", cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)))
                except Exception:  # unsupported embedded format
                    continue
        doc.close()
    else:
        pil = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        out.append(("image", cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)))
    return out


def assess_quality(img: np.ndarray, face: DetectedFace, min_size: int) -> FaceQuality:
    import cv2

    x, y, w, h = face.box
    crop = img[max(y, 0):y + h, max(x, 0):x + w]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.size else np.zeros((1, 1), np.uint8)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var()) if crop.size else 0.0
    bright = float(gray.mean())
    issues = []
    if min(w, h) < min_size:
        issues.append(f"Face is small ({min(w, h)} px; at least {min_size} px recommended).")
    if sharp < 30:
        issues.append("Face region is blurred or heavily compressed.")
    if bright < 50:
        issues.append("Face region is under-exposed.")
    if bright > 215:
        issues.append("Face region is over-exposed.")
    if face.score < 0.85:
        issues.append(f"Low face-detection confidence ({face.score:.2f}).")
    usable = min(w, h) >= min_size * 0.6 and sharp >= 15 and 30 <= bright <= 235
    return FaceQuality(int(w), int(h), round(sharp, 1), round(bright, 1), issues, usable)


# ============================================================================ providers
class FaceProvider(ABC):
    name: str
    model: str
    metric: str = "cosine"

    @property
    def can_compare(self) -> bool:
        return True

    @abstractmethod
    def detect(self, img: np.ndarray) -> list[DetectedFace]: ...

    @abstractmethod
    def similarity(self, img_a: np.ndarray, face_a: DetectedFace, img_b: np.ndarray, face_b: DetectedFace) -> float: ...

    def aligned_crop(self, img: np.ndarray, face: DetectedFace) -> np.ndarray:
        x, y, w, h = face.box
        return img[max(y, 0):y + h, max(x, 0):x + w].copy()


class OpenCVSFaceProvider(FaceProvider):
    name = "opencv_sface"
    model = "YuNet 2023mar + SFace 2021dec (OpenCV Zoo)"

    def __init__(self, model_dir) -> None:
        import cv2

        det = model_dir / "face_detection_yunet_2023mar.onnx"
        rec = model_dir / "face_recognition_sface_2021dec.onnx"
        if not det.exists() or not rec.exists():
            raise FileNotFoundError(f"Face models not found in {model_dir}; run scripts/download_face_models.py")
        self._detector = cv2.FaceDetectorYN.create(str(det), "", (320, 320), score_threshold=0.7, nms_threshold=0.3)
        self._recognizer = cv2.FaceRecognizerSF.create(str(rec), "")

    def detect(self, img: np.ndarray) -> list[DetectedFace]:
        h, w = img.shape[:2]
        scale = min(1.0, 1280 / max(h, w))  # YuNet is fast but very large renders gain nothing
        small = img if scale == 1.0 else __import__("cv2").resize(img, (int(w * scale), int(h * scale)))
        self._detector.setInputSize((small.shape[1], small.shape[0]))
        _, faces = self._detector.detect(small)
        out = []
        for f in faces if faces is not None else []:
            box = tuple(int(round(v / scale)) for v in f[:4])
            out.append(DetectedFace(box, float(f[14]), [float(v / scale) for v in f[4:14]]))
        return out

    def _feature(self, img: np.ndarray, face: DetectedFace) -> np.ndarray:
        row = np.array([*face.box, *face.landmarks, face.score], dtype=np.float32)
        return self._recognizer.feature(self._recognizer.alignCrop(img, row))

    def aligned_crop(self, img: np.ndarray, face: DetectedFace) -> np.ndarray:
        row = np.array([*face.box, *face.landmarks, face.score], dtype=np.float32)
        return self._recognizer.alignCrop(img, row)

    def similarity(self, img_a, face_a, img_b, face_b) -> float:
        import cv2

        fa, fb = self._feature(img_a, face_a), self._feature(img_b, face_b)
        score = float(self._recognizer.match(fa, fb, cv2.FaceRecognizerSF_FR_COSINE))
        del fa, fb  # embeddings are never persisted
        return score


class HaarDetectionOnlyProvider(FaceProvider):
    """Fallback when recognition models are missing: can say whether a face is present, cannot compare."""

    name = "opencv_haar_detection_only"
    model = "Haar cascade frontalface_default"

    def __init__(self) -> None:
        import cv2

        self._cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")

    @property
    def can_compare(self) -> bool:
        return False

    def detect(self, img: np.ndarray) -> list[DetectedFace]:
        import cv2

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        found = self._cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(40, 40))
        return [DetectedFace(tuple(int(v) for v in f), 0.8) for f in found]

    def similarity(self, *a) -> float:  # pragma: no cover - guarded by can_compare
        raise RuntimeError("comparison unavailable")


@lru_cache
def get_face_provider() -> FaceProvider | None:
    s = get_settings()
    if s.face_provider == "disabled":
        return None
    try:
        return OpenCVSFaceProvider(s.face_model_dir)
    except Exception as exc:
        log.warning("SFace provider unavailable (%s); falling back to detection only", exc)
        try:
            return HaarDetectionOnlyProvider()
        except Exception:
            return None


# ============================================================================ verification
@dataclass
class FaceFinding:
    image: np.ndarray | None
    face: DetectedFace | None
    faces_found: int
    quality: FaceQuality | None
    note: str

    def public(self) -> dict[str, Any]:
        return {"faces_found": self.faces_found, "face": self.face.public() if self.face else None,
                "quality": self.quality.to_dict() if self.quality else None, "note": self.note}


@dataclass
class PhotoResult:
    outcome: PhotoOutcome
    provider: str
    provider_model: str | None
    similarity: float | None
    threshold: float | None
    margin: float | None
    reference: FaceFinding
    photo: FaceFinding
    limitations: list[str]
    review_required: bool
    reference_crop: bytes | None = None
    photo_crop: bytes | None = None


def find_face(provider: FaceProvider, images: list[tuple[str, np.ndarray]], *, require_single: bool, min_size: int) -> FaceFinding:
    best: tuple[np.ndarray, DetectedFace] | None = None
    total = 0
    for label, img in images:
        faces = provider.detect(img)
        if require_single:
            total = max(total, len(faces))
        else:
            total += len(faces)
        for f in faces:
            f.source = label
            area = f.box[2] * f.box[3]
            if best is None or (f.score, area) > (best[1].score, best[1].box[2] * best[1].box[3]):
                best = (img, f)
    if best is None:
        return FaceFinding(None, None, 0, None, "No face detected.")
    if require_single and total > 1:
        return FaceFinding(best[0], best[1], total, None, f"{total} faces detected; the customer photograph must show one person.")
    q = assess_quality(best[0], best[1], min_size)
    return FaceFinding(best[0], best[1], total, q, "Face detected." if q.usable else "Face detected but image quality is poor.")


def _jpeg(img: np.ndarray) -> bytes:
    import cv2

    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return buf.tobytes() if ok else b""


def verify_photo(reference: tuple[bytes, str], photo: tuple[bytes, str], provider: FaceProvider | None = None) -> PhotoResult:
    """reference/photo: (bytes, content_type)."""
    s = get_settings()
    provider = provider if provider is not None else get_face_provider()
    limitations = list(STANDARD_LIMITATIONS)
    empty = FaceFinding(None, None, 0, None, "Not analysed.")
    if provider is None:
        return PhotoResult(PhotoOutcome.PROVIDER_UNAVAILABLE, "none", None, None, None, None, empty, empty,
                           ["Face verification is disabled or no provider is installed."], True)

    ref = find_face(provider, load_candidate_images(*reference), require_single=False, min_size=s.face_min_size_px)
    pho = find_face(provider, load_candidate_images(*photo), require_single=True, min_size=s.face_min_size_px)

    def result(outcome, sim=None, review=True):
        crops = {}
        if ref.face is not None and ref.image is not None:
            crops["reference_crop"] = _jpeg(provider.aligned_crop(ref.image, ref.face))
        if pho.face is not None and pho.image is not None and pho.faces_found == 1:
            crops["photo_crop"] = _jpeg(provider.aligned_crop(pho.image, pho.face))
        lim = limitations + [f"Reference: {i}" for i in (ref.quality.issues if ref.quality else [])] \
                          + [f"Photograph: {i}" for i in (pho.quality.issues if pho.quality else [])]
        return PhotoResult(outcome, provider.name, provider.model, None if sim is None else round(sim, 4),
                           s.face_match_threshold if provider.can_compare else None,
                           s.face_inconclusive_margin if provider.can_compare else None, ref, pho, lim, review, **crops)

    if ref.face is None or pho.face is None:
        return result(PhotoOutcome.NO_FACE_DETECTED)
    if pho.faces_found > 1:
        return result(PhotoOutcome.MULTIPLE_FACES)
    if not (ref.quality and ref.quality.usable and pho.quality and pho.quality.usable):
        return result(PhotoOutcome.POOR_QUALITY)
    if not provider.can_compare:
        return result(PhotoOutcome.PROVIDER_UNAVAILABLE)

    sim = provider.similarity(ref.image, ref.face, pho.image, pho.face)
    thr, margin = s.face_match_threshold, s.face_inconclusive_margin
    if sim >= thr + margin:
        clean = not ref.quality.issues and not pho.quality.issues
        return result(PhotoOutcome.LIKELY_MATCH, sim, review=not clean)
    if sim <= thr - margin:
        return result(PhotoOutcome.LIKELY_DIFFERENT, sim)
    return result(PhotoOutcome.INCONCLUSIVE, sim)
