"""
The specimen a results panel names, when it isn't blood.

A panel naming a specimen other than blood makes its tests other tests: a
bare "Creatinine" under "Urine Biochemistry" is not serum creatinine, and
cortisol under "Saliva" is not serum cortisol, so the two never share a
trend or a "latest" value. Every such word counts: a spot and a 24-hour
urine are two tests as well. Serum and plasma are both blood here: the
analyte catalog does not tell them apart.

The patient summary's series and the find_values tool share this, so a
trend and a tool's answer group values the same way.
See docs/adr/0007-pages-built-by-code.md.
"""

import re

SPECIMENS = (
    "urine", "urinary", "urinalysis", "csf", "cerebrospinal", "stool",
    "faecal", "fecal", "fluid", "ascitic", "pleural", "peritoneal",
    "pericardial", "synovial", "saliva", "salivary", "sputum", "semen",
    "seminal", "swab", "sweat", "24 hour", "spot",
)  # fmt: skip
_DAY_LONG = re.compile(r"\b24\s*-?\s*(?:hours?|hrs?|h)\b")


def specimen(panel: str | None) -> str | None:
    """The non-blood specimen words a panel's name holds, joined, or None."""
    words = " ".join(panel.casefold().split()) if panel else ""
    words = _DAY_LONG.sub("24 hour", words)
    found = [w for w in SPECIMENS if re.search(rf"\b{w}\b", words)]
    return "+".join(found) or None
