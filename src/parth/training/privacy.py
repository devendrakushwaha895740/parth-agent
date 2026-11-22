import json
import re
from typing import Any

_RESUME_MARKERS = re.compile(r"\b(resum[eé]|curriculum vitae|candidate profile|\bcv\b)", re.I)
_RESUME_FIELDS = re.compile(r"(resume|curriculum.?vitae|candidate.?data|cv.?text)", re.I)
_RESUME_SECTIONS = re.compile(r"\b(experience|education|skills|employment|qualifications|references)\b", re.I)
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_PHONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,}\d(?!\w)")


def contains_resume_data(value: Any) -> bool:
    serialized = json.dumps(value, ensure_ascii=False, default=str)
    if _EMAIL.search(serialized) or _PHONE.search(serialized):
        return True
    if isinstance(value, dict) and any(
        str(key).casefold() in {"url", "title", "page_url"}
        and isinstance(item, str)
        and _RESUME_MARKERS.search(item)
        for key, item in value.items()
    ):
        return True
    if _has_resume_field(value):
        return True
    section_count = len(_RESUME_SECTIONS.findall(serialized))
    if section_count >= 2 and len(serialized) > 500:
        return True
    return len(serialized) > 180 and bool(_RESUME_MARKERS.search(serialized)) and section_count > 0


def _has_resume_field(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if _RESUME_FIELDS.search(str(key)) and len(json.dumps(item, ensure_ascii=False, default=str)) > 40:
                return True
            if _has_resume_field(item):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_has_resume_field(item) for item in value)
    return False
