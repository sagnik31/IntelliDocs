"""
The filing eval cases (scripts/evals/filing/cases.json), for the filing fault
check (evals/filing_faultcheck.py): every printed patient and vendor name in
the synthetic datasets' answer keys, grouped by the entity each stands for,
plus written variants and the words the fault check varies (titles, company
suffixes). Run `python -m dataset.filing` to write it; a test keeps it in
step with the answer keys. Synthetic names only.

The medical names are grouped by the patient each document was uploaded to,
except a document whose printed name is another person's (d16, uploaded to
the wrong patient), which is an entity of its own. A document with no
printed name is listed as unnamed. The vendors are grouped by name as
printed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from domains.medical.validators.patient import names_match

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
FILING_DIR = EVALS_DIR / "filing"
DATASETS = {
    "medical": EVALS_DIR / "dataset",
    "finance": EVALS_DIR / "finance" / "dataset",
}

# The words the fault check adds, drops and swaps, per entity kind: the
# titles the scope names, and company suffixes as invoices print them.
VOCABULARY = {
    "patient": {
        "titles": ["Mr.", "Mrs.", "Ms.", "Dr.", "Shri", "Smt."],
        "swaps": [["Mr.", "Shri"], ["Mrs.", "Smt."], ["Ms.", "Kumari"], ["Dr.", "Dr"]],
    },
    "vendor": {
        "suffixes": [
            "Pvt. Ltd.",
            "Private Limited",
            "(P) Ltd",
            "Ltd",
            "Limited",
            "LLP",
        ],
        "swaps": [
            ["Pvt. Ltd.", "Private Limited"],
            ["Pvt. Ltd.", "Pvt Ltd"],
            ["LLP", "L.L.P."],
            ["&", "and"],
        ],
    },
}

# Written variants: how another document might print the same entity, or a
# near name that is another entity's. "of" names the dataset entity.
WRITTEN = [
    {"of": "Meera Iyer", "text": "MEERA IYER", "expect": "same"},
    {"of": "Meera Iyer", "text": "Smt. Meera  Iyer", "expect": "same"},
    {"of": "Meera Iyer", "text": "Meena Iyer", "expect": "different"},
    {"of": "Rohan Kulkarni", "text": "Shri. Rohan Kulkarni", "expect": "same"},
    {"of": "Rohan Kulkarni", "text": "Rohan Kulkarni.", "expect": "same"},
    {"of": "Rohan Kulkarni", "text": "Rohit Kulkarni", "expect": "different"},
    {"of": "Fatima Shaikh", "text": "Kumari Fatima Shaikh", "expect": "same"},
    {"of": "Fatima Shaikh", "text": "Fatima Sheikh", "expect": "different"},
    {"of": "Arjun Menon", "text": "Dr Arjun Menon", "expect": "same"},
    {"of": "Kabir Sethi", "text": "Mr Kabir Sethi", "expect": "same"},
    {"of": "Nandini Bose", "text": "Ms.Nandini Bose", "expect": "same"},
    {"of": "Nandini Bose", "text": "Nandini", "expect": "different"},
    {
        "of": "Kaveri Office Supplies Pvt. Ltd.",
        "text": "KAVERI OFFICE SUPPLIES PRIVATE LIMITED",
        "expect": "same",
    },
    {
        "of": "Kaveri Office Supplies Pvt. Ltd.",
        "text": "Kaveri Office Supplies (P) Ltd.",
        "expect": "same",
    },
    {
        "of": "Kaveri Office Supplies Pvt. Ltd.",
        "text": "Kaveri Office Supply Pvt. Ltd.",
        "expect": "different",
    },
    {
        "of": "Mysore Electricals & Hardware",
        "text": "Mysore Electricals and Hardware",
        "expect": "same",
    },
    {
        "of": "Mysore Electricals & Hardware",
        "text": "Mysore Electrical & Hardware",
        "expect": "different",
    },
    {
        "of": "Nimbus Cloud Services LLP",
        "text": "Nimbus Cloud Services L.L.P.",
        "expect": "same",
    },
    {"of": "Lotus Print House", "text": "LOTUS PRINT-HOUSE", "expect": "same"},
    {"of": "Green Leaf Grocers", "text": "Greenleaf Grocers", "expect": "same"},
    {
        "of": "Deccan Steel Traders",
        "text": "Deccan Steels Traders",
        "expect": "different",
    },
]

# Two entities whose names read the same once normalised: filed together
# until a person splits them (docs/limitations.md). Labelled, so the fault
# check counts their merge as expected rather than as a failure.
LIMITATIONS = [
    {
        "of": "Deccan Steel Traders",
        "text": "Deccan Steel Traders Pvt. Ltd.",
        "why": "a firm and a company of the same name differ only by the suffix",
    },
    {
        "of": "Rohan Kulkarni",
        "text": "Kulkarni Rohan",
        "why": "word order is kept, so a reversed name is not the same name",
        "expect": "missed",
    },
]


def _load(domain: str) -> tuple[dict, dict[str, dict]]:
    base = DATASETS[domain]
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    keys = {
        d["id"]: json.loads((base / d["key"]).read_text(encoding="utf-8"))
        for d in manifest["documents"]
    }
    return manifest, keys


def _printed(holder: dict | None) -> str | None:
    name = ((holder or {}).get("printed") or {}).get("name")
    return name["text"] if name else None


def _entity(domain, kind, name):
    return {
        "domain": domain,
        "entity": kind,
        "name": name,
        "printed": [],
        "documents": [],
    }


def build() -> dict:
    entities: dict[tuple[str, str], dict] = {}
    unnamed = []
    manifest, keys = _load("medical")
    patients = {p["key"]: p["name"] for p in manifest["patients"]}
    for doc in manifest["documents"]:
        printed = _printed(keys[doc["id"]].get("patient"))
        if printed is None:
            unnamed.append({"domain": "medical", "document": doc["id"]})
            continue
        own = patients[doc["patient"]]
        name = own if names_match(printed, own) else printed
        entity = entities.setdefault(
            ("medical", name), _entity("medical", "patient", name)
        )
        entity["documents"].append(doc["id"])
        if printed not in entity["printed"]:
            entity["printed"].append(printed)
    manifest, keys = _load("finance")
    for doc in manifest["documents"]:
        printed = _printed(keys[doc["id"]].get("vendor"))
        if printed is None:
            unnamed.append({"domain": "finance", "document": doc["id"]})
            continue
        entity = entities.setdefault(
            ("finance", printed), _entity("finance", "vendor", printed)
        )
        entity["documents"].append(doc["id"])
        if printed not in entity["printed"]:
            entity["printed"].append(printed)
    names = {e["name"] for e in entities.values()}
    for row in [*WRITTEN, *LIMITATIONS]:
        if row["of"] not in names:
            raise ValueError(f"written variant of no dataset entity: {row['of']!r}")
    return {
        "about": (
            "Synthetic. Written by `python -m dataset.filing` from the datasets'"
            " answer keys; read by `python -m evals.filing_faultcheck`."
        ),
        "entities": list(entities.values()),
        "unnamed": unnamed,
        "vocabulary": VOCABULARY,
        "written": WRITTEN,
        "limitations": LIMITATIONS,
    }


def render() -> str:
    return json.dumps(build(), indent=2, ensure_ascii=False) + "\n"


def write(target: Path = FILING_DIR) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    path = target / "cases.json"
    path.write_text(render(), encoding="utf-8", newline="\n")
    return path


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else FILING_DIR
    print(f"wrote {write(target)}")


if __name__ == "__main__":
    main()
