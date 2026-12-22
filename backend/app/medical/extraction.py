"""Medical information extraction from OCR text (deterministic, no LLM).

For every test it captures: name, printed value, unit, the reference interval *as printed on the
report*, source document, page, source line and an extraction confidence. Nothing is invented:

* a test row with no printed value is recorded as ``missing`` (never filled in), and a value that
  is printed but cannot be read (an OCR error such as ``1O.4``) is recorded as ``unreadable`` with
  the text exactly as printed - it is never corrected;
* a missing reference interval stays missing (the validator will return UNABLE_TO_VALIDATE);
* BMI is calculated only when both height (cm/m) and weight (kg) are printed, and it gets no
  reference interval unless the report prints one.

Table rows are read either as column cells (PDF text layers rebuilt by ``layout_text``, columns
separated by wide gaps) or as single lines. Pages without a text layer (scanned forms, ID cards,
photographs) need an OCR engine; without one they are reported as unreadable, never guessed.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from app.models.enums import DocumentType, MEDICAL_DOCUMENT_TYPES

NUM = r"[-+]?\d+(?:[.,]\d+)?"
# Units: letters/%/µ followed by unit characters; excludes words that start a reference column.
UNIT = (r"(?!(?:ref|reference|normal|range|bio|to|up|upto|less|more|below|above|and|or|desirable|optimal)\b)"
        r"(?:10\^\d+/[a-zA-Zµμ]+|/[a-zA-Z]+|[a-zA-Zµμ%][a-zA-Zµμ%0-9.^²³]*(?:/[a-zA-Zµμ0-9.^²³]+)*)")

# test code -> (display name, anchored alias regexes). Order matters only for readability:
# aliases are anchored at line start, so "VLDL" never matches the LDL alias.
KNOWN_TESTS: dict[str, tuple[str, list[str]]] = {
    "creatinine": ("Serum Creatinine", [r"serum\s+creatinine", r"s\.\s*creatinine", r"creatinine(?!\s+clearance)"]),
    "egfr": ("eGFR", [r"e\s*-?\s*gfr", r"estimated\s+gfr", r"gfr\s*[,(-]?\s*estimated\)?", r"(?:estimated\s+)?glomerular\s+filtration\s+rate"]),
    "hba1c": ("HbA1c", [r"hb\s*a1c", r"glyc(?:at|osyl)ated\s+ha?emoglobin(?:\s*\(\s*hba1c\s*\))?"]),
    "fasting_blood_sugar": ("Fasting Blood Sugar", [r"fasting\s+blood\s+(?:sugar|glucose)", r"fasting\s+plasma\s+glucose",
                                                    r"fbs\b", r"(?:plasma\s+)?glucose\s*[,(-]?\s*fasting\)?",
                                                    r"blood\s+sugar\s*\(\s*fasting\s*\)"]),
    "total_cholesterol": ("Total Cholesterol", [r"total\s+cholesterol", r"cholesterol\s*[,-]?\s*total",
                                                r"serum\s+cholesterol", r"cholesterol\b(?!\s*/)"]),
    "triglycerides": ("Triglycerides", [r"(?:serum\s+)?triglycerides?"]),
    "hdl": ("HDL Cholesterol", [r"hdl(?:\s*[-\s]?\s*cholesterol)?(?!\s*/)\b", r"high\s+density\s+lipoprotein"]),
    "ldl": ("LDL Cholesterol", [r"ldl(?:\s*[-\s]?\s*cholesterol)?(?!\s*/)\b", r"low\s+density\s+lipoprotein"]),
    "vldl": ("VLDL Cholesterol", [r"vldl(?:\s*[-\s]?\s*cholesterol)?\b", r"very\s+low\s+density\s+lipoprotein"]),
    "haemoglobin": ("Haemoglobin", [r"ha?emoglobin\b(?!\s*a1c)", r"hb\b(?!\s*a1c)"]),
}
_KNOWN_RX = [(code, name, re.compile(rf"^\s*(?:serum\s+|s\.\s*)?(?:{alias})", re.IGNORECASE)) for code, (name, aliases) in KNOWN_TESTS.items()
             for alias in aliases]

# Generic lab rows are accepted only with a printed reference interval and a name that is not
# an administrative label (dates, numbers, patient data).
_STOP_NAMES = re.compile(r"^(?:date|time|age|sex|gender|no|number|id|phone|mobile|pin|page|bill|invoice|report|sample|"
                         r"collected|received|reported|ref(?:\.|erred)?\s*by|patient|name|address|uhid|lab\s*no|"
                         r"policy|dob|height|weight|pulse|blood\s+pressure|bp|bmi|test(?:\s+name)?|investigation|"
                         r"parameter)\b", re.IGNORECASE)

_ROW = re.compile(
    rf"^\s*(?P<name>[A-Za-z][A-Za-z0-9 ,()'./%+\-]*?[A-Za-z)%])\s*[:\-–]?\s+"
    rf"(?P<cmp>[<>≤≥]=?\s*)?(?P<value>{NUM})(?![/\-.]\d)\s*(?P<flag>\b[HL]\b|\*)?\s*"
    rf"(?P<unit>{UNIT})?\s*(?P<rest>.*)$")
_TEXT_VALUE = re.compile(r"^\s*[:\-–]?\s*(?P<text>negative|positive|reactive|non[\s-]?reactive|nil|absent|present|"
                         r"not\s+detected|detected|trace)\b", re.IGNORECASE)

_RANGES = [
    ("between", re.compile(rf"(?P<a>{NUM})\s*(?:-|–|—|to)\s*(?P<b>{NUM})\s*(?P<u>{UNIT})?", re.IGNORECASE)),
    ("max", re.compile(rf"(?P<op><=|<|≤|up\s*to|upto|less\s+than|below)\s*(?P<b>{NUM})\s*(?P<u>{UNIT})?", re.IGNORECASE)),
    ("min", re.compile(rf"(?P<op>>=|>|≥|more\s+than|greater\s+than|above)\s*(?P<a>{NUM})\s*(?P<u>{UNIT})?", re.IGNORECASE)),
]

_VITALS: dict[str, tuple[str, re.Pattern[str]]] = {
    "height": ("Height", re.compile(rf"^\s*height\s*(?:\(\s*(?P<u0>cm|m)\s*\))?\s*[:\-–]?\s*(?P<value>{NUM})\s*(?P<unit>cm|m|mtrs?|metres?|meters?)?\b", re.I)),
    "weight": ("Weight", re.compile(rf"^\s*weight\s*(?:\(\s*(?P<u0>kg)\s*\))?\s*[:\-–]?\s*(?P<value>{NUM})\s*(?P<unit>kgs?|kilograms?)?\b", re.I)),
    "pulse_rate": ("Pulse Rate", re.compile(rf"^\s*(?:pulse(?:\s+rate)?|heart\s+rate)\s*[:\-–]?\s*(?P<value>{NUM})\s*(?P<unit>bpm|/\s*min|beats\s*/\s*min(?:ute)?)?", re.I)),
    "bmi": ("BMI", re.compile(rf"^\s*(?:bmi|body\s+mass\s+index)\s*[:\-–]?\s*(?P<value>{NUM})\s*(?P<unit>kg/m2|kg/m²)?", re.I)),
}
_BP = re.compile(r"^\s*(?:blood\s+pressure|b\.?p\.?)\s*[:\-–]?\s*(?P<sys>\d{2,3})\s*/\s*(?P<dia>\d{2,3})\s*(?P<unit>mm\s*of\s*hg|mm\s*hg|mmhg)?", re.I)
_BP_REF = re.compile(r"(?P<s1>\d{2,3})\s*-\s*(?P<s2>\d{2,3})\s*/\s*(?P<d1>\d{2,3})\s*-\s*(?P<d2>\d{2,3})")

_ECG_PAGE = re.compile(r"\b(?:ecg|ekg|electrocardiogram|qrsd?|qtc[bf]?|pri|pr\s+interval|p-r-t)\b", re.IGNORECASE)
_ECG_PARAM = re.compile(r"\b(?P<k>AR|VR|HR|QRSD?|QTc[BF]?|QT|PRI|PR|P-R-T)\s*:\s*(?P<v>[\d.]+\s*(?:bpm|ms|°)?(?:\s+[\d.]+°)*)")
_ECG_INTERPRETATION = re.compile(r"\b(?:sinus|rhythm|brady|tachy|arrhythmi|fibrillation|flutter|block|bundle|st[\s-]?(?:t|segment|elevation|depression)|"
                                 r"t[\s-]?wave|q[\s-]?wave|axis|hypertrophy|ischemi|ischaemi|infarct|normal\s+ecg|"
                                 r"within\s+normal\s+limits|abnormal|borderline|correlate\s+clinically|ectopic|premature)", re.IGNORECASE)
_ECG_LABEL = re.compile(r"^\s*(?:ecg\s+)?(?:findings|impression|interpretation|conclusion|remarks|ecg\s+report)\s*[:\-–]\s*(?P<text>.+)$", re.I)


_MEDICAL = {t.value for t in MEDICAL_DOCUMENT_TYPES}


@dataclass
class ExtractedTest:
    test_code: str
    test_name: str
    section: str  # lab | vital | derived
    value_text: str | None
    value: Decimal | None
    unit: str | None
    reference_text: str | None = None
    reference_min: Decimal | None = None
    reference_max: Decimal | None = None
    reference_min_inclusive: bool = True
    reference_max_inclusive: bool = True
    reference_unit: str | None = None
    document_id: str | None = None
    page: int | None = None
    source_line: str | None = None
    method: str = "pattern"
    confidence: float = 0.0
    occurrence: int = 1
    result_type: str = "numeric"  # numeric | qualitative | range | bound | missing | unreadable
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("value", "reference_min", "reference_max"):
            d[k] = None if d[k] is None else str(d[k])
        return d


_GROUPED = re.compile(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d{1,2}(?:,\d{2})*,\d{3}(?:\.\d+)?")


_GROUPED_TOKEN = re.compile(rf"(?<![\d.,])(?:{_GROUPED.pattern})(?![\d,])")


def to_decimal(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    r = raw.strip().replace(" ", "")
    if _GROUPED.fullmatch(r):  # thousands separators, western (1,234,567) or Indian (1,50,000)
        r = r.replace(",", "")
    else:
        r = r.replace(",", ".")  # decimal comma
    try:
        return Decimal(r)
    except InvalidOperation:
        return None


def normalize_unit(u: str | None) -> str | None:
    """Spelling-only normalisation (case, spaces, µ/u, superscripts). No unit conversion."""
    if not u:
        return None
    n = u.strip().lower().replace(" ", "").replace("μ", "u").replace("µ", "u").replace("²", "2").replace("³", "3")
    return {"mm of hg": "mmhg", "mmofhg": "mmhg", "/min": "bpm", "beats/min": "bpm", "beats/minute": "bpm",
            "kgs": "kg", "kilogram": "kg", "kilograms": "kg", "mtr": "m", "mtrs": "m", "metre": "m", "metres": "m",
            "meter": "m", "meters": "m", "gm/dl": "g/dl", "gms/dl": "g/dl", "mg%": "mg/dl"}.get(n, n)


def parse_reference(rest: str) -> dict[str, Any] | None:
    """Find the reference interval printed after the value. Returns None when there is none."""
    rest = rest.replace(">/=", ">=").replace("</=", "<=").replace("=>", ">=").replace("=<", "<=")
    rest = _GROUPED_TOKEN.sub(lambda m: m.group(0).replace(",", ""), rest)  # "1,50,000 - 4,50,000"
    for kind, rx in _RANGES:
        m = rx.search(rest)
        if not m:
            continue
        unit = m.groupdict().get("u")
        if kind == "between":
            a, b = to_decimal(m.group("a")), to_decimal(m.group("b"))
            if a is None or b is None or a > b:
                continue
            return {"text": m.group(0).strip(), "min": a, "max": b, "min_inc": True, "max_inc": True, "unit": unit}
        op = m.group("op").lower().replace(" ", "")
        if kind == "max":
            return {"text": m.group(0).strip(), "min": None, "max": to_decimal(m.group("b")), "min_inc": True,
                    "max_inc": op not in ("<", "lessthan", "below"), "unit": unit}
        return {"text": m.group(0).strip(), "min": to_decimal(m.group("a")), "max": None,
                "min_inc": op not in (">", "morethan", "greaterthan", "above"), "max_inc": True, "unit": unit}
    return None


def _known(line: str) -> tuple[str, str, int] | None:
    for code, name, rx in _KNOWN_RX:
        if m := rx.match(line):
            return code, name, m.end()
    return None


# ------------------------------------------------------------------ table rows (column cells)
_QUAL = re.compile(r"^(?:negative|positive|non[\s-]?reactive|reactive|nil|absent|present|normal|abnormal|clear|hazy|"
                   r"turbid|cloudy|trace|not\s+detected|detected|(?:pale|dark|light)?\s*(?:yellow|straw|amber|red|brown)|"
                   r"\+{1,4})$", re.IGNORECASE)
_UNIT_CELL = re.compile(rf"^(?:{UNIT})$", re.IGNORECASE)
# Labs often print interpretation categories instead of one interval ("Desirable : <200 / Borderline: 200-239").
# Only the category that describes the normal/desirable state is used as the reference interval.
_CATEGORY = re.compile(r"^(?P<label>[A-Za-z][A-Za-z /]*?)\s*(?::|-(?=\s*[<>]))\s*(?P<rest>.*)$")
_ACCEPTED_CATEGORY = re.compile(r"^(?:desirable(?:\s*/\s*low\s+risk)?|optimal|normal|low\s+risk|non[\s-]?diabetic|"
                                r"reference(?:\s+range)?|ref(?:\.|erence)?\s+interval)$", re.IGNORECASE)
_CELL_SPLIT = re.compile(r"\s{3,}")
# Units that never belong to a test result: they come from explanatory text ("adults (>=20 years)").
_NON_RESULT_UNIT = re.compile(r"^(?:years?|yrs?|months?|days?|hours?|hrs?|is|of|in|the)$", re.IGNORECASE)
_PROSE_WORDS = 12  # a same-line row with more words than this is a sentence, not a result row


def parse_reference_cell(cell: str | None) -> tuple[dict[str, Any] | None, list[str]]:
    """Reference interval from a table cell, with notes on how it was read."""
    if not cell:
        return None, []
    notes: list[str] = []
    text = cell.strip()
    if (m := _CATEGORY.match(text)) and not re.match(r"^\d", text):
        label = m.group("label").strip()
        if not _ACCEPTED_CATEGORY.match(label):
            return None, [f"Reference column shows the category '{label}', not a reference interval."]
        notes.append(f"The lab prints interpretation categories; the '{label}' category is used as the reference interval.")
        text = m.group("rest")
    ref = parse_reference(text)
    if ref:
        ref["text"] = cell.strip()
    return ref, notes


def parse_cells(line: str) -> ExtractedTest | None:
    """Parse a table row whose columns are separated by wide gaps: Name | Value | [Unit] | [Reference]."""
    cells = [c.strip() for c in _CELL_SPLIT.split(line.strip()) if c.strip()]
    if len(cells) < 2:
        return None
    name, value_cell, rest = cells[0], cells[1], cells[2:]
    if ":" in name or not re.match(r"[A-Za-z]", name) or len(name) > 90 or _STOP_NAMES.match(name):
        return None
    unit = None
    if rest and _UNIT_CELL.match(rest[0]) and parse_reference(rest[0]) is None and not _QUAL.match(rest[0]):
        unit = rest.pop(0)
    ref_cell = rest[0] if rest else None

    known = _known(name)
    code, display = (known[0], known[1]) if known else (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:64], name)
    t = ExtractedTest(code, display, "lab", value_cell, None, unit, source_line=line.strip())
    if known and display != name:
        t.notes.append(f"Printed as '{name}'.")

    if vm := re.fullmatch(rf"(?P<cmp>[<>≤≥]=?\s*)?(?P<value>{NUM}|{_GROUPED.pattern})\s*(?P<flag>[HL*])?", value_cell):
        if vm.group("cmp"):
            t.result_type = "bound"
            t.notes.append(f"Result reported as a bound ('{value_cell}'), not an exact value.")
        else:
            t.value = to_decimal(vm.group("value"))
            t.value_text = vm.group("value")
    elif re.fullmatch(rf"{NUM}\s*[-–]\s*{NUM}", value_cell):
        t.result_type = "range"
        t.notes.append(f"Result reported as a range ('{value_cell}'), not a single value.")
    elif _QUAL.match(value_cell):
        t.result_type = "qualitative"
        if ref_cell:
            t.reference_text = ref_cell
        return t
    else:
        return _missing_value_row(t, known is not None, value_cell, cells[2:])

    if t.result_type in ("bound", "range") and not unit and not ref_cell:
        return None  # an interpretation table row ("Non diabetic   <5.7"), not a result
    ref, notes = parse_reference_cell(ref_cell)
    t.notes.extend(notes)
    if ref:
        t.reference_text, t.reference_min, t.reference_max = ref["text"], ref["min"], ref["max"]
        t.reference_min_inclusive, t.reference_max_inclusive, t.reference_unit = ref["min_inc"], ref["max_inc"], ref["unit"]
    elif ref_cell:
        t.reference_text = ref_cell
    return t


_MISSING_VALUE = re.compile(r"^(?:-{1,3}|—|–|n/?a|not\s+done|not\s+tested|pending|awaited|result\s+awaited)$", re.IGNORECASE)
# A value cell that is meant to be a number but was mis-read: digits mixed with letters OCR
# typically confuses with digits (O, o, I, l, |, S, B) or stray symbols, or more than one decimal point.
_GARBLED_VALUE = re.compile(r"^(?!(?:" + _GROUPED.pattern + r")$)(?=.*\d)"
                            r"(?:(?=.*[OoIl|SB?#~_])[\dOoIl|SB.,?#~_]{1,12}|\d+(?:[.,]\d+){2,})$")


def _missing_value_row(t: ExtractedTest, known: bool, value_cell: str, after: list[str]) -> ExtractedTest | None:
    """A test row whose value column is empty, a placeholder ("-", "N/A", "Pending") or unreadable
    ("1O.4", "0.9?").

    Recorded (as result_type "missing" or "unreadable") only when the row is clearly a test row: a
    known test, or any test with both a unit and a parseable reference interval. Headings,
    interpretation tables and administrative rows never qualify. An unreadable value is kept exactly
    as printed and never corrected.
    """
    placeholder = bool(_MISSING_VALUE.match(value_cell))
    garbled = not placeholder and bool(_GARBLED_VALUE.match(value_cell))
    cells = list(after) if placeholder or garbled else [value_cell, *after]
    unit = None
    if cells and _UNIT_CELL.match(cells[0]) and parse_reference(cells[0]) is None and not _QUAL.match(cells[0]):
        unit = cells.pop(0)
    ref_cell = cells[0] if cells else None
    ref, notes = parse_reference_cell(ref_cell)
    if len(cells) > 1 or (ref_cell and ref is None and not notes):
        return None  # extra or unreadable columns: not a recognisable result row
    if not (known and (unit or ref or placeholder or garbled)) and not (unit and ref):
        return None
    if garbled:
        t.result_type, t.value_text, t.value, t.unit = "unreadable", value_cell[:64], None, unit
        t.notes.append(f"The printed value '{value_cell}' could not be read as a number (possible OCR error); "
                       "it was kept as printed and not corrected.")
    else:
        t.result_type, t.value_text, t.value, t.unit = "missing", None, None, unit
        t.notes.append(f"No result value is printed on the report (value column shows '{value_cell}')." if placeholder
                       else "No result value is printed on the report.")
    t.notes.extend(notes)
    if ref:
        t.reference_text, t.reference_min, t.reference_max = ref["text"], ref["min"], ref["max"]
        t.reference_min_inclusive, t.reference_max_inclusive, t.reference_unit = ref["min_inc"], ref["max_inc"], ref["unit"]
    elif ref_cell:
        t.reference_text = ref_cell
    return t


def parse_lab_line(line: str) -> ExtractedTest | None:
    if _CELL_SPLIT.search(line.strip()):
        return parse_cells(line)
    if len(line.split()) > _PROSE_WORDS:
        return None
    known = _known(line)
    m = _ROW.match(line)
    if known:
        code, display, end = known
        tail = line[end:]
        # the matched alias may stop mid-name ("Serum Creatinine (Jaffe)"): skip to the first value
        vm = re.search(rf"(?P<cmp>[<>≤≥]=?\s*)?(?P<value>{NUM})(?![/\-.]\d)\s*(?P<flag>\b[HL]\b|\*)?\s*(?P<unit>{UNIT})?\s*(?P<rest>.*)$", tail)
        tm = _TEXT_VALUE.match(re.sub(r"^[^:\-–]*?(?=[:\-–]|\s{2,})", "", tail)) if not vm else None
        if vm is None and tm is None:
            return None
        if tm is not None:
            return ExtractedTest(code, display, "lab", tm.group("text"), None, None, source_line=line.strip(),
                                 notes=["Result is not numeric."])
        cmp_, value_raw, unit, rest = vm.group("cmp"), vm.group("value"), vm.group("unit"), vm.group("rest")
        if len(tail[:vm.start()].split()) > 4:  # the value belongs to a later phrase, not this test
            return None
    elif m and not _STOP_NAMES.match(m.group("name")):
        cmp_, value_raw, unit, rest = m.group("cmp"), m.group("value"), m.group("unit"), m.group("rest")
        display = re.sub(r"\s+", " ", m.group("name")).strip(" :-")
        code = re.sub(r"[^a-z0-9]+", "_", display.lower()).strip("_")[:64]
        if parse_reference(rest) is None:  # unknown tests are recorded only with a printed interval
            return None
    else:
        return None

    if unit and _NON_RESULT_UNIT.match(unit):
        return None
    ref = parse_reference(rest)
    t = ExtractedTest(code, display, "lab", (f"{cmp_.strip()}{value_raw}" if cmp_ else value_raw),
                      None if cmp_ else to_decimal(value_raw), unit, source_line=line.strip())
    if cmp_:
        t.notes.append(f"Result reported as a bound ('{cmp_.strip()}{value_raw}'), not an exact value.")
    if ref:
        t.reference_text, t.reference_min, t.reference_max = ref["text"], ref["min"], ref["max"]
        t.reference_min_inclusive, t.reference_max_inclusive, t.reference_unit = ref["min_inc"], ref["max_inc"], ref["unit"]
    return t


def _vitals(line: str) -> list[ExtractedTest]:
    out: list[ExtractedTest] = []
    if m := _BP.match(line):
        unit = "mmHg" if m.group("unit") else None
        ref = _BP_REF.search(line[m.end():])
        for code, name, key, lo, hi in (("bp_systolic", "Blood Pressure (Systolic)", "sys", "s1", "s2"),
                                        ("bp_diastolic", "Blood Pressure (Diastolic)", "dia", "d1", "d2")):
            t = ExtractedTest(code, name, "vital", m.group(key), Decimal(m.group(key)), unit, source_line=line.strip())
            if ref:
                t.reference_text, t.reference_min, t.reference_max = ref.group(0), Decimal(ref.group(lo)), Decimal(ref.group(hi))
            out.append(t)
        return out
    for code, (name, rx) in _VITALS.items():
        if m := rx.match(line):
            unit = m.group("unit") or m.groupdict().get("u0")
            t = ExtractedTest(code, name, "vital", m.group("value"), to_decimal(m.group("value")), unit, source_line=line.strip())
            if ref := parse_reference(line[m.end():]):
                t.reference_text, t.reference_min, t.reference_max = ref["text"], ref["min"], ref["max"]
                t.reference_min_inclusive, t.reference_max_inclusive, t.reference_unit = ref["min_inc"], ref["max_inc"], ref["unit"]
            out.append(t)
            break
    return out


def calculate_bmi(height: ExtractedTest | None, weight: ExtractedTest | None) -> ExtractedTest | None:
    """BMI only when both values are numeric with known units (cm or m; kg)."""
    if not height or not weight or height.value is None or weight.value is None:
        return None
    hu, wu = normalize_unit(height.unit), normalize_unit(weight.unit)
    if wu != "kg" or hu not in ("cm", "m"):
        return None
    metres = height.value / Decimal(100) if hu == "cm" else height.value
    if metres <= 0:
        return None
    bmi = (weight.value / (metres * metres)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return ExtractedTest("bmi", "BMI", "derived", str(bmi), bmi, "kg/m2", document_id=weight.document_id, page=weight.page,
                         source_line=f"Calculated from height {height.value_text} {height.unit} and weight {weight.value_text} {weight.unit}",
                         method="calculated", confidence=min(height.confidence, weight.confidence),
                         notes=["Calculated by the system; no reference interval is printed on the report."])


def extract_medical(documents: list[dict[str, Any]]) -> dict[str, Any]:
    """documents: dicts with id, document_type, detected_type, page_texts (or text), ocr_confidence,
    extracted_fields, original_filename. Returns {tests, ecg, applicant_fields, documents}."""
    tests: list[ExtractedTest] = []
    ecg: list[dict[str, Any]] = []
    applicant: list[dict[str, Any]] = []
    doc_notes: list[dict[str, Any]] = []

    for d in documents:
        dtype = d.get("detected_type") or d.get("document_type")
        conf = float(d.get("ocr_confidence") or 0.0)
        for fname in ("full_name", "patient_name", "insured_name", "date_of_birth", "age", "gender", "address", "aadhaar_number"):
            if f := (d.get("extracted_fields") or {}).get(fname):
                applicant.append({"document_id": d["id"], "document_type": dtype, "field": fname, "value": f.get("value"),
                                  "page": f.get("page"), "confidence": f.get("confidence")})
        page_meta = {m.get("page"): m for m in (d.get("page_meta") or [])}
        page_types = {pno: m.get("detected_type") for pno, m in page_meta.items() if m.get("detected_type")}
        is_medical = (dtype in _MEDICAL or d.get("document_type") in _MEDICAL
                      or any(t in _MEDICAL for t in page_types.values()))
        if not is_medical:
            continue
        pages = d.get("page_texts") or [d.get("text") or ""]
        found = 0
        height = weight = None
        printed_bmi = False
        seen: dict[str, int] = {}
        skipped_pages: list[int] = []
        unreadable_pages: list[int] = []
        for pno, page_text in enumerate(pages, start=1):
            if not page_text.strip():
                unreadable_pages.append(pno)
                continue
            if page_types.get(pno) and page_types[pno] not in _MEDICAL:
                skipped_pages.append(pno)  # an ID card or other non-medical page bundled into the same PDF
                continue
            pconf = float(page_meta.get(pno, {}).get("confidence", conf) or 0.0)
            is_ecg_page = (page_meta.get(pno, {}).get("detected_type") == DocumentType.ECG_REPORT.value
                           or dtype == DocumentType.ECG_REPORT.value or len(_ECG_PAGE.findall(page_text)) >= 2)
            for line in page_text.splitlines():
                if not line.strip():
                    continue
                if is_ecg_page:
                    params = {m.group("k"): m.group("v").strip() for m in _ECG_PARAM.finditer(line)}
                    if len(params) >= 2:
                        ecg.append({"document_id": d["id"], "page": pno, "kind": "measurements", "parameters": params,
                                    "text": line.strip(), "confidence": round(0.9 * pconf, 3)})
                        continue
                    first = _CELL_SPLIT.split(line.strip())[0]
                    if e := _ECG_LABEL.match(first):
                        first = e.group("text")
                    elif not _ECG_INTERPRETATION.search(first) or re.match(r"\s*disclaimer", first, re.I):
                        first = None
                    if first:
                        ecg.append({"document_id": d["id"], "page": pno, "kind": "interpretation", "text": first.strip(),
                                    "confidence": round(0.85 * pconf, 3)})
                        continue
                elif e := _ECG_LABEL.match(line):
                    if re.search(r"\b(?:ecg|ekg|rhythm|qrs|st\s+segment)\b", line, re.I):
                        ecg.append({"document_id": d["id"], "page": pno, "kind": "interpretation", "text": e.group("text").strip(),
                                    "confidence": round(0.85 * pconf, 3)})
                        continue
                for t in _vitals(line) or ([lab] if (lab := parse_lab_line(line)) else []):
                    t.document_id, t.page = d["id"], pno
                    t.confidence = round((0.9 if t.test_code in KNOWN_TESTS or t.section == "vital" else 0.8) * pconf, 3)
                    n = seen.get(t.test_code, 0)
                    seen[t.test_code] = n + 1
                    t.occurrence = n + 1
                    if n:  # same test printed twice on one document: keep both, distinguish the key
                        t.notes.append(f"Occurrence {n + 1} of this test in the document.")
                    tests.append(t)
                    found += 1
                    height = t if t.test_code == "height" else height
                    weight = t if t.test_code == "weight" else weight
                    printed_bmi = printed_bmi or t.test_code == "bmi"
        if not printed_bmi and (bmi := calculate_bmi(height, weight)):
            tests.append(bmi)
        doc_notes.append({"document_id": d["id"], "document_type": dtype, "pages": len(pages), "tests_found": found,
                          "ocr_confidence": conf, "readable": bool("".join(pages).strip()),
                          "unreadable_pages": unreadable_pages, "non_medical_pages": skipped_pages})

    return {"tests": tests, "ecg": ecg, "applicant_fields": applicant, "documents": doc_notes}
