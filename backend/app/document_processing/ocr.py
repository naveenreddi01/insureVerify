"""OCR abstraction layer.

Providers:
* ``AzureDocumentIntelligenceOCR`` - Azure AI Document Intelligence ``prebuilt-layout`` with
  key-value pair extraction. Preferred for scanned documents and photos.
* ``LocalOCR`` - PyMuPDF text layer for digital PDFs; Tesseract (if installed) for images and
  scanned pages after OpenCV clean-up. Confidence is reported honestly so downstream checks can
  treat weak extractions as *data quality* issues, never as fraud.
"""
from __future__ import annotations

import io
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.core.config import get_settings

log = logging.getLogger(__name__)

PDF_TYPES = {"application/pdf"}
IMAGE_TYPES = {"image/jpeg", "image/png", "image/tiff", "image/bmp", "image/webp"}


@dataclass
class OCRResult:
    text: str
    page_count: int
    confidence: float  # 0..1 - mean word/line confidence, or a heuristic estimate
    provider: str
    key_values: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)  # per-page text, index 0 = page 1
    # per page: {"page", "source": text_layer|ocr|none, "confidence", "chars"}
    page_meta: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.pages:
            self.pages = [self.text] if self.text else []
        if not self.page_meta:
            self.page_meta = [{"page": i, "source": self.provider, "confidence": round(self.confidence, 3),
                               "chars": len(t.strip())} for i, t in enumerate(self.pages, start=1)]


class OCRProvider(ABC):
    name: str

    @abstractmethod
    def extract(self, data: bytes, content_type: str) -> OCRResult: ...


class AzureDocumentIntelligenceOCR(OCRProvider):
    name = "azure_document_intelligence"

    def __init__(self, endpoint: str, key: str):
        from azure.ai.documentintelligence import DocumentIntelligenceClient
        from azure.core.credentials import AzureKeyCredential

        self.client = DocumentIntelligenceClient(endpoint, AzureKeyCredential(key))

    def extract(self, data: bytes, content_type: str) -> OCRResult:
        from azure.ai.documentintelligence.models import AnalyzeDocumentRequest, DocumentAnalysisFeature

        poller = self.client.begin_analyze_document(
            "prebuilt-layout",
            AnalyzeDocumentRequest(bytes_source=data),
            features=[DocumentAnalysisFeature.KEY_VALUE_PAIRS],
        )
        result = poller.result()
        confidences = [w.confidence for p in (result.pages or []) for w in (p.words or []) if w.confidence is not None]
        kv: dict[str, str] = {}
        for pair in result.key_value_pairs or []:
            if pair.key and pair.value and pair.key.content:
                kv[pair.key.content.strip().rstrip(":")] = (pair.value.content or "").strip()
        return OCRResult(
            text=result.content or "",
            page_count=len(result.pages or []),
            confidence=sum(confidences) / len(confidences) if confidences else 0.0,
            provider=self.name,
            key_values=kv,
            pages=["\n".join(line.content for line in (p.lines or [])) for p in (result.pages or [])],
        )


def layout_text(page) -> str:
    """Page text rebuilt as visual rows from word positions.

    PDF text order often puts each table cell on its own line (test name, then value, unit and
    reference interval as separate lines). Grouping words that share a baseline restores rows
    like ``Serum Creatinine   0.94   mg/dl   0.2 - 1.2``; a wide horizontal gap becomes two
    spaces so downstream parsers can tell columns apart.
    """
    words = page.get_text("words")  # x0, y0, x1, y1, word, block, line, word_no
    if not words:
        return ""
    words.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows: list[list[tuple]] = []
    for w in words:
        yc, h = (w[1] + w[3]) / 2, max(w[3] - w[1], 1.0)
        if rows:
            last = rows[-1]
            ryc = sum((x[1] + x[3]) / 2 for x in last) / len(last)
            if abs(yc - ryc) <= 0.45 * h:
                last.append(w)
                continue
        rows.append([w])
    out = []
    for row in rows:
        row.sort(key=lambda w: w[0])
        parts, prev = [], None
        for w in row:
            if prev is not None:
                gap = w[0] - prev[2]
                char_w = (prev[2] - prev[0]) / max(len(prev[4]), 1)
                parts.append("    " if gap > max(2.5 * char_w, 6.0) else " ")
            parts.append(w[4])
            prev = w
        out.append("".join(parts))
    return "\n".join(out)


def tesseract_command() -> str | None:
    """The Tesseract binary: ``TESSERACT_CMD``, else PATH, else the usual Windows install folders."""
    import os
    import shutil

    from app.core.config import get_settings

    configured = get_settings().tesseract_cmd
    if configured:
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        if base:
            cand = os.path.join(base, "Tesseract-OCR", "tesseract.exe")
            if os.path.isfile(cand):
                return cand
    return None


class LocalOCR(OCRProvider):
    name = "local"

    def extract(self, data: bytes, content_type: str) -> OCRResult:
        if content_type in PDF_TYPES:
            return self._pdf(data)
        if content_type in IMAGE_TYPES:
            return self._image(data)
        if content_type.startswith("text/"):
            text = data.decode("utf-8", errors="replace")
            return OCRResult(text=text, page_count=1, confidence=1.0, provider="plain_text")
        return OCRResult("", 0, 0.0, self.name, warnings=[f"Unsupported content type {content_type}"])

    def _pdf(self, data: bytes) -> OCRResult:
        import pymupdf as fitz

        doc = fitz.open(stream=data, filetype="pdf")
        texts, warnings, scanned_pages, meta = [], [], 0, []
        for page in doc:
            t = layout_text(page)
            if len(t.strip()) < 20:  # page is probably a scan - rasterise and OCR it
                scanned_pages += 1
                pix = page.get_pixmap(dpi=200)
                ocr = self._image(pix.tobytes("png"))
                t = ocr.text
                warnings.extend(ocr.warnings)
                meta.append({"page": page.number + 1, "source": "ocr" if t.strip() else "none",
                             "confidence": round(ocr.confidence, 3), "chars": len(t.strip())})
            else:
                meta.append({"page": page.number + 1, "source": "text_layer", "confidence": 1.0, "chars": len(t.strip())})
            texts.append(t)
        page_count = doc.page_count
        doc.close()
        # Native text layer is exact; OCR'd pages are less certain.
        conf = 1.0 if page_count and scanned_pages == 0 else max(0.2, 1.0 - 0.6 * scanned_pages / max(page_count, 1))
        return OCRResult("\n".join(texts), page_count, conf, "pymupdf" if not scanned_pages else "pymupdf+tesseract",
                         warnings=sorted(set(warnings)), pages=texts, page_meta=meta)

    def _image(self, data: bytes) -> OCRResult:
        try:
            import pytesseract
            from PIL import Image

            cmd = tesseract_command()
            if cmd:
                pytesseract.pytesseract.tesseract_cmd = cmd

            from app.document_processing.preprocess import clean_for_ocr

            img = clean_for_ocr(Image.open(io.BytesIO(data)))
            d = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
            words = [(w, float(c)) for w, c in zip(d["text"], d["conf"]) if w.strip() and float(c) >= 0]
            text = pytesseract.image_to_string(img)
            conf = sum(c for _, c in words) / (100 * len(words)) if words else 0.0
            return OCRResult(text, 1, conf, "tesseract")
        except Exception as exc:  # tesseract binary missing etc.
            log.warning("Local image OCR unavailable: %s", exc)
            return OCRResult("", 1, 0.0, self.name,
                             warnings=["Image OCR unavailable locally - configure Azure Document Intelligence"])


class OCRService:
    def __init__(self) -> None:
        s = get_settings()
        self.azure: OCRProvider | None = None
        if s.ocr_provider in ("auto", "azure") and s.azure_di_endpoint and s.azure_di_key:
            try:
                self.azure = AzureDocumentIntelligenceOCR(s.azure_di_endpoint, s.azure_di_key)
            except ImportError:
                log.warning("azure-ai-documentintelligence not installed; falling back to local OCR")
        self.local = LocalOCR()
        self.mode = s.ocr_provider

    def extract(self, data: bytes, content_type: str) -> OCRResult:
        if self.azure and self.mode == "azure":
            return self.azure.extract(data, content_type)
        if self.azure and self.mode == "auto":
            # Digital PDFs are exact with PyMuPDF; send scans/images to Azure.
            local = self.local.extract(data, content_type) if content_type in PDF_TYPES else None
            if local and local.confidence >= 0.99 and local.text.strip():
                return local
            try:
                return self.azure.extract(data, content_type)
            except Exception as exc:
                log.exception("Azure DI failed, using local OCR")
                res = local or self.local.extract(data, content_type)
                res.warnings.append(f"Azure Document Intelligence failed: {exc}")
                return res
        return self.local.extract(data, content_type)
