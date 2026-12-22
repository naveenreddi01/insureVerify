"""Photo verification: decision logic (fake provider) and the real OpenCV provider on synthetic,
face-free images. No real person's photograph is used anywhere in the test suite."""
import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.models.enums import PhotoOutcome
from app.verification.photo import (
    STANDARD_LIMITATIONS,
    DetectedFace,
    FaceProvider,
    OpenCVSFaceProvider,
    load_candidate_images,
    verify_photo,
)


def png(w=400, h=300, color="white") -> bytes:
    im = Image.new("RGB", (w, h), color)
    ImageDraw.Draw(im).rectangle((40, 40, 160, 160), outline="black", width=3)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def noisy_png(w=400, h=300) -> bytes:
    """Textured image so the quality check (sharpness/brightness) has something to measure."""
    rng = np.random.default_rng(0)
    arr = (rng.integers(60, 200, (h, w, 3))).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, "PNG")
    return buf.getvalue()


class FakeProvider(FaceProvider):
    """Deterministic stand-in: face count per call and a fixed similarity."""

    name, model = "fake", "fake-1"

    def __init__(self, faces_per_image=(1, 1), sim=0.8, size=150, score=0.95, compare=True):
        self.faces = list(faces_per_image)
        self.sim, self.size, self.score, self.compare, self.calls = sim, size, score, compare, 0

    @property
    def can_compare(self):
        return self.compare

    def detect(self, img):
        n = self.faces[min(self.calls, len(self.faces) - 1)]
        self.calls += 1
        return [DetectedFace((10 + 5 * i, 10, self.size, self.size), self.score, [0.0] * 10) for i in range(n)]

    def similarity(self, *a):
        return self.sim


REF, PHOTO = (noisy_png(), "image/png"), (noisy_png(), "image/png")


@pytest.mark.parametrize("sim,outcome,review", [
    (0.80, PhotoOutcome.LIKELY_MATCH, False),
    (0.37, PhotoOutcome.INCONCLUSIVE, True),  # within ±margin of the 0.363 threshold
    (0.10, PhotoOutcome.LIKELY_DIFFERENT, True),
])
def test_threshold_bands(sim, outcome, review):
    r = verify_photo(REF, PHOTO, FakeProvider(sim=sim))
    assert r.outcome == outcome and r.review_required is review
    assert r.similarity == sim and r.threshold == 0.363 and r.margin == 0.06
    assert all(lim in r.limitations for lim in STANDARD_LIMITATIONS)  # limitations always reported


def test_no_face_multiple_faces_poor_quality_and_no_comparator():
    assert verify_photo(REF, PHOTO, FakeProvider(faces_per_image=(0, 1))).outcome == PhotoOutcome.NO_FACE_DETECTED
    assert verify_photo(REF, PHOTO, FakeProvider(faces_per_image=(1, 2))).outcome == PhotoOutcome.MULTIPLE_FACES
    tiny = verify_photo(REF, PHOTO, FakeProvider(size=20))
    assert tiny.outcome == PhotoOutcome.POOR_QUALITY and tiny.review_required
    assert any("small" in lim for lim in tiny.limitations)
    r = verify_photo(REF, PHOTO, FakeProvider(compare=False))
    assert r.outcome == PhotoOutcome.PROVIDER_UNAVAILABLE and r.similarity is None


def test_low_detection_confidence_forces_review_even_on_match():
    r = verify_photo(REF, PHOTO, FakeProvider(sim=0.9, score=0.75))
    assert r.outcome == PhotoOutcome.LIKELY_MATCH and r.review_required


def test_disabled_provider():
    from app.core.config import get_settings

    get_settings().face_provider = "disabled"
    from app.verification.photo import get_face_provider

    get_face_provider.cache_clear()
    try:
        assert verify_photo(REF, PHOTO).outcome == PhotoOutcome.PROVIDER_UNAVAILABLE
    finally:
        get_settings().face_provider = "opencv_sface"
        get_face_provider.cache_clear()


def test_public_output_contains_no_pixels_or_embeddings():
    r = verify_photo(REF, PHOTO, FakeProvider())
    pub = r.reference.public()
    assert set(pub) == {"faces_found", "face", "quality", "note"}
    assert set(pub["face"]) == {"box", "detection_score", "source"}


def test_pdf_candidates_include_pages_and_embedded_images():
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(50, 50, 250, 200), stream=png(200, 150, "gray"))
    labels = [label for label, _ in load_candidate_images(doc.tobytes(), "application/pdf")]
    assert labels == ["page 1", "page 1, embedded image 1"]


@pytest.fixture(scope="module")
def real_provider():
    from app.core.config import get_settings

    try:
        return OpenCVSFaceProvider(get_settings().face_model_dir)
    except FileNotFoundError:
        pytest.skip("face models not downloaded (python scripts/download_face_models.py)")


def test_real_provider_reports_no_face_on_synthetic_images(real_provider):
    r = verify_photo((png(), "image/png"), (png(color="gray"), "image/png"), real_provider)
    assert r.outcome == PhotoOutcome.NO_FACE_DETECTED and r.review_required
    assert r.reference.faces_found == 0 and r.photo.faces_found == 0
