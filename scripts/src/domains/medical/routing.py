"""
The medical pack's routing rules: what in a document's text says it is
medical. The router (pipeline/route.py) adds up the weights of the rules
found and decides by rule only when this score clears its threshold and no
other domain's comes near. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

Medical is what someone looking after a person's health needs: lab reports
and prescriptions, which the pack parses, and clinical documents it can't
parse yet (a discharge summary, an imaging report). The rules start from
the classify step's keyword signals (domains/medical/classify.py) and add
the signs of a clinical document. A bill that names medicines, tests or
procedures is finance: the finance pack's bill-structure rules weigh more
than these clinical words.

The weights were set on the routing eval set (scripts/evals/routing/): a
lab report's or a prescription's own layout weighs 2, a word that also
turns up on bills (a laboratory's name, a dosage form, a test's name)
weighs 1.
"""

from pipeline.route import Rule, RuleEvidence, score

D = "medical"

# The column headers of a results table, in a Markdown transcription
# (between pipes) or a PDF's text layer (a cell on its own line).
_CELL_START, _CELL_END = r"(?:^|\|)[ \t]*", r"[ \t]*(?:\||$)"


def _cell(words: str) -> str:
    return f"{_CELL_START}(?:{words}){_CELL_END}"


RULES: tuple[Rule, ...] = (
    # A lab report.
    Rule(f"{D}.reference_range",
         r"\b(biological\s+)?ref(erence|\.)?\s*(range|interval|value)s?\b", 2),
    Rule(f"{D}.normal_range", r"\bnormal\s+(range|value)s?\b", 2),
    Rule(f"{D}.result_column", _cell(r"results?|observed\s+values?"), 1),
    Rule(f"{D}.unit_column", _cell(r"units?"), 1),
    Rule(f"{D}.test_column", _cell(r"(test|investigation|parameter)s?(\s+name)?"), 1),
    Rule(f"{D}.ref_in_brackets", r"\(\s*ref\.?\s*:", 1),
    Rule(f"{D}.lab_unit",
         r"\d\s*(mg/dl|g/dl|mmol/l|µiu/ml|uiu/ml|miu/l|ng/ml|ng/dl|pg/ml|µg/dl|"
         r"mcg/dl|u/l|iu/l|meq/l|/cumm|mill/cumm|/hpf|mm/hr|mg/l)(?![a-z])", 2),
    Rule(f"{D}.sample",
         r"\b(sample|specimen)\s+(collected|received|type|id|no|date)\b", 1),
    Rule(f"{D}.end_of_report", r"\bend\s+of\s+report\b", 1),
    Rule(f"{D}.collected", r"\bcollect(ed|ion)\s*(on|at|date|time)?\s*:", 1),
    Rule(f"{D}.reported", r"\breport(ed)?\s*(on|date|time)\s*:", 1),
    Rule(f"{D}.laboratory", r"\b(laborator(y|ies)|diagnostics|patholog(y|ist))\b", 1),
    Rule(f"{D}.analyte",
         r"\b(ha?emoglobin|platelets?|creatinine|cholesterol|triglycerides|"
         r"bilirubin|glucose|hba1c|tsh|sgot|sgpt|urea|ferritin|wbc|rbc)\b", 1),
    # A prescription.
    Rule(f"{D}.rx", r"(\bR[xX]\b|℞)", 2, case_sensitive=True),
    Rule(f"{D}.dosage_form", r"\b(tab|cap|syp|inj|caps|tabs)\b\.?", 1),
    Rule(f"{D}.dose_pattern", r"\b[0-9½]+\s*-\s*[0-9½]+\s*-\s*[0-9½]+\b", 2),
    Rule(f"{D}.frequency", r"\b(OD|BD|BID|TDS|TID|QID|HS|SOS|PRN)\b", 1,
         case_sensitive=True),
    Rule(f"{D}.food_timing",
         r"\b(before|after|with)\s+(food|meals?|breakfast|lunch|dinner)\b", 1),
    Rule(f"{D}.medicine_column", _cell(r"(medicine|drug)s?(\s+name)?"), 1),
    # Any clinical document.
    Rule(f"{D}.clinical_finding",
         r"\b(diagnosis|impression|findings|clinical\s+history|"
         r"chief\s+complaints?|c/o)\s*:", 2),
    Rule(f"{D}.discharge",
         r"\bdischarge\s+(summary|note)\b|\bdate\s+of\s+(admission|discharge)\b|"
         r"\bcourse\s+in\s+hospital\b|\bmedications?\s+on\s+discharge\b", 2),
    Rule(f"{D}.imaging",
         r"\b(x-?ray|radiology|radiodiagnosis|ultrasonography|sonography|"
         r"ct\s+scan|mri|angiography)\b", 1),
    Rule(f"{D}.patient_label", r"\bpatient(\s+name)?\s*:", 1),
    Rule(f"{D}.age_sex", r"\bage\s*/\s*(sex|gender)\b", 1),
    Rule(f"{D}.uhid", r"\b(UHID|MRN|IP\s+No)\b", 1, case_sensitive=True),
    Rule(f"{D}.clinician",
         r"\b(MBBS|MD|DM|DCP|DNB|DGO|FRCS)\b|\b(ref(erred)?\.?\s+by|"
         r"ordering\s+physician|consultant)\s*:", 1),
)  # fmt: skip


def routing_rules(text: str) -> RuleEvidence:
    """The medical rules found in a text, and their score."""
    return score(text, RULES)
