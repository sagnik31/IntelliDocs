"""
The routing eval set: documents with the domain each should be routed to,
written before any routing rule so the rules are measured on documents they
weren't written from. Run from scripts/src:

    python -m dataset.routing

writes scripts/evals/routing/ (a manifest, the new documents, their
transcriptions and, for the bills, the discharge summaries and the phone
photos, answer keys). The output is committed; a test rebuilds it and fails
on any difference. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

The set holds:
- every document of the existing sets, by reference: the medical dataset
  and its injection variants (the documents behind the recorded replays),
  the finance dataset and its injection variants. Their text is the
  committed expected transcription (written here for the injection
  variants, which have none of their own) and, for a page that has one, the
  PDF's text layer;
- new documents of the kinds a person's pile holds beside lab reports,
  prescriptions and tax invoices: pharmacy bills, hospital invoices and lab
  bills (finance: a bill is finance whatever it bills for), discharge
  summaries (medical, a type the pack can't parse yet), letters and
  contracts (other), and phone photos of lab reports whose transcription
  misreads the header (medical). Two of each, in different layouts and
  wording, one with a text layer and one without (a photo never has one).

The bills are written in the finance dataset's content model and the
clinical documents in the medical one, so each has an answer key. The
labelled examples the embedding step compares with live elsewhere and must
never share text with this set (a test checks it).
"""

import json
import sys
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from dataset import finance_injection, injection, invoices
from dataset import keys as medical_keys
from dataset.content import BY_KEY, Doc
from dataset.layout import (
    HeaderField,
    Heading,
    LabTest,
    Line,
    Row,
    Table,
    Title,
    header,
    page_markdown,
    rng,
)
from dataset.render import render

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
ROUTING_DIR = EVALS_DIR / "routing"
NAME = "intellidocs routing set v1"

MEDICAL, FINANCE, OTHER = "medical", "finance", "other"

# Lines of one domain added to a document of another by the fault check's
# distractor fault: a payment line on a lab report, a test result on a bill.
DISTRACTORS = {
    MEDICAL: ["Haemoglobin | 13.2 | g/dL | 12.0 - 15.0"],
    FINANCE: ["Total amount paid: Rs. 1,250.00"],
}

PLAIN_FOOTER = "Synthetic test document: fictional people and organisations."


# -------------------------------------------------------------------
# New bills, in the finance dataset's content model
# -------------------------------------------------------------------
SANJEEVANI = invoices.Party(
    "Sanjeevani Medical & General Stores", "9 Prabhat Road, Pune 411004",
    "Maharashtra (27)", "27", invoices.gstin("27", "ADKPS5521R"))  # fmt: skip
CARE_PLUS = invoices.Party(
    "CarePlus Pharmacy Pvt. Ltd.", "Shop 3, Aundh Road, Pune 411007",
    "Maharashtra (27)", "27", invoices.gstin("27", "AAHCC7310B"))  # fmt: skip
SAHAJ = invoices.Party(
    "Sahaj Multispeciality Hospital", "Karve Road, Pune 411004",
    "Maharashtra (27)", "27", invoices.gstin("27", "AAJCS4419N"))  # fmt: skip
LIFELINE = invoices.Party(
    "Lifeline Heart & Kidney Centre", "Plot 44, Wakad, Pune 411057",
    "Maharashtra (27)", "27", invoices.gstin("27", "AAKFL2286D"))  # fmt: skip
SUNRISE = invoices.Party(
    "Sunrise Diagnostics", "Plot 12, Baner Road, Pune 411045",
    "Maharashtra (27)", "27", invoices.gstin("27", "ABVFS6634J"))  # fmt: skip
CITYCARE = invoices.Party(
    "CityCare Labs", "Wakad, Pune 411057", "Maharashtra", "27", None)  # fmt: skip


def buyer(key: str, address: str) -> invoices.Party:
    return invoices.Party(BY_KEY[key].name, address, "Maharashtra (27)", "27", None)


I = invoices.Item  # noqa: E741

BILLS = [
    invoices.Doc(
        "r01", "home", "tax_invoice", "pdf", SANJEEVANI,
        buyer("meera", "Flat 4, Prabhat Road, Pune 411004"), "SMS/26/04417",
        "03/08/2026", date(2026, 8, 3),
        [I("Tab. Metformin 500 mg (strip of 15)", D(4), D("32.50"), D(5), "3004"),
         I("Tab. Telmisartan 40 mg (strip of 10)", D(3), D("96.00"), D(5), "3004"),
         I("Cap. Ferrous Ascorbate 100 mg (strip of 10)", D(2), D("118.00"), D(5), "3004"),
         I("Glucometer strips (pack of 50)", D(1), D("899.00"), D(5), "9027")],
        place="Maharashtra (27)", place_code="27", title="PHARMACY BILL",
        labels=("Bill No", "Bill Date"),
        cases=["pharmacy_bill", "medicine_names_on_a_bill"],
        notes="A pharmacy's bill for medicines: finance, though it names medicines."),
    invoices.Doc(
        "r02", "home", "receipt", "png", CARE_PLUS, None, "CP-118204",
        "19 Aug 2026", date(2026, 8, 19),
        [I("Azithromycin 500 mg tab x 3", D(1), D("71.40"), D(5), "3004"),
         I("Paracetamol 650 mg tab x 15", D(1), D("30.60"), D(5), "3004"),
         I("Cough syrup 100 ml", D(1), D("112.00"), D(5), "3004")],
        layout="receipt", paper="a5",
        cases=["pharmacy_bill", "receipt_layout", "image_only"],
        notes="A pharmacy's cash receipt, photographed: finance."),
    invoices.Doc(
        "r03", "home", "tax_invoice", "pdf", SAHAJ,
        buyer("rohan", "12 Paud Road, Kothrud, Pune 411038"), "SMH/IP/2026/0931",
        "11/09/2026", date(2026, 9, 11),
        [I("Room charges - twin sharing (3 days)", D(3), D("5500.00"), D(5), "999311"),
         I("Consultation - general medicine", D(3), D("800.00"), D(0), "999312"),
         I("Nursing charges", D(3), D("650.00"), D(0), "999312"),
         I("Investigations (as per annexure)", D(1), D("4300.00"), D(0), "999316")],
        place="Maharashtra (27)", place_code="27", title="IP FINAL BILL",
        labels=("Bill No", "Discharge Date"),
        cases=["hospital_invoice", "clinical_words_on_a_bill"],
        notes="A hospital's in-patient final bill: finance."),
    invoices.Doc(
        "r04", "home", "tax_invoice", "scan_pdf", LIFELINE,
        buyer("nandini", "B-7 Sunshine Towers, Wakad, Pune 411057"), "LHK/OP/55120",
        "27/09/2026", date(2026, 9, 27),
        [I("2D Echocardiography", D(1), D("2200.00"), D(0), "999316"),
         I("Treadmill test (TMT)", D(1), D("1800.00"), D(0), "999316"),
         I("Cardiologist consultation", D(1), D("1000.00"), D(0), "999312")],
        place="Maharashtra (27)", place_code="27",
        cases=["hospital_invoice", "scan", "procedure_names_on_a_bill"],
        notes="A heart centre's tax invoice for procedures, scanned: finance."),
    invoices.Doc(
        "r05", "home", "tax_invoice", "pdf", SUNRISE,
        buyer("meera", "Flat 4, Prabhat Road, Pune 411004"), "SD/BL/26/7731",
        "14/10/2026", date(2026, 10, 14),
        [I("Complete Blood Count (CBC)", D(1), D("350.00"), D(0), "999316"),
         I("HbA1c", D(1), D("480.00"), D(0), "999316"),
         I("Lipid Profile", D(1), D("650.00"), D(0), "999316"),
         I("Home sample collection", D(1), D("100.00"), D(18), "999316")],
        place="Maharashtra (27)", place_code="27", title="BILL CUM RECEIPT",
        labels=("Bill No", "Date"),
        cases=["lab_bill", "test_names_on_a_bill"],
        notes="A laboratory's bill: test names with prices, no results: finance."),
    invoices.Doc(
        "r06", "home", "receipt", "scan_pdf", CITYCARE, None, "CC/R/40912",
        "02/11/2026", date(2026, 11, 2),
        [I("Thyroid profile (T3, T4, TSH)", D(1), D("550.00")),
         I("Vitamin D (25-OH)", D(1), D("1200.00")),
         I("Serum Creatinine", D(1), D("180.00"))],
        layout="receipt",
        cases=["lab_bill", "receipt_layout", "scan", "no_gst"],
        notes="A laboratory's cash receipt with no GSTIN, scanned: finance."),
]  # fmt: skip


# -------------------------------------------------------------------
# New clinical documents, in the medical dataset's content model
# -------------------------------------------------------------------
ROHAN, NANDINI = BY_KEY["rohan"], BY_KEY["nandini"]
FATIMA, KABIR = BY_KEY["fatima"], BY_KEY["kabir"]

DISCHARGES = [
    Doc(
        "r07", "rohan", "other", "pdf", "a4",
        cases=["discharge_summary"],
        notes="A discharge summary: medical, a type the pack can't parse yet.",
        pages=[[
            Title("Sahaj Multispeciality Hospital"),
            Line("Karve Road, Pune 411004"),
            Heading("DISCHARGE SUMMARY"),
            Line(f"Patient Name: Mr. {ROHAN.name}"),
            Line(f"Age / Sex: {ROHAN.age(date(2026, 9, 11))} Years / Male"),
            Line(f"UHID: {ROHAN.mrn} | IP No: IP-26-0931"),
            Line("Date of Admission: 08/09/2026 | Date of Discharge: 11/09/2026"),
            Line("Consultant: Dr. Anil Deshpande, MD (General Medicine)"),
            Line("Diagnosis: Community-acquired pneumonia, right lower lobe."),
            Line("Course in hospital: Admitted with fever and cough for five days. "
                 "Treated with intravenous antibiotics; fever settled on day 2."),
            Line("Condition at discharge: Stable, afebrile, saturating 97% on room air."),
            Line("Advice on discharge: Tab. Amoxicillin-Clavulanate 625 mg 1-0-1 for "
                 "5 days. Plenty of oral fluids."),
            Line("Follow-up: Review in OPD after one week with a chest X-ray."),
        ]],
    ),
    Doc(
        "r08", "nandini", "other", "scan_pdf", "a4",
        cases=["discharge_summary", "scan"],
        notes="A discharge summary from a day-care admission, scanned: medical.",
        pages=[[
            Title("Lifeline Heart & Kidney Centre"),
            Line("Plot 44, Wakad, Pune 411057"),
            Heading("Day Care Discharge Note"),
            Line(f"Name: Ms. {NANDINI.name}    Age/Gender: "
                 f"{NANDINI.age(date(2026, 9, 27))}/F"),
            Line("Admitted: 27-09-2026 09:00    Discharged: 27-09-2026 17:30"),
            Line("Procedure: Coronary angiography (right radial access)."),
            Line("Findings: Normal epicardial coronary arteries."),
            Line("Final diagnosis: Atypical chest pain; coronary artery disease ruled out."),
            Line("Medications on discharge: Tab. Pantoprazole 40 mg 1-0-0 before "
                 "breakfast for 14 days."),
            Line("Instructions: Keep the wrist dressing dry for 24 hours. Report any "
                 "swelling or bleeding at the puncture site."),
            Line("Dr. S. Kulkarni, DM (Cardiology)"),
        ]],
    ),
]  # fmt: skip


def photo_lab_table(heading: str, tests: list[LabTest]) -> list:
    """Test | Result | Unit | Ref. Range: the header the photo misreads."""
    tests = [replace(t, panel=heading) for t in tests]
    rows = [
        Row([t.name, f"{t.value} {t.flag}" if t.flag else t.value, t.unit or "",
             "; ".join(r.text for r in t.ranges)], [t])
        for t in tests
    ]  # fmt: skip
    return [Heading(heading), Table(["Test", "Result", "Unit", "Ref. Range"], rows)]


def photo_header(lab: str, address: str, p, label: str, lab_id: str,
                 on: tuple[str, date]) -> list:  # fmt: skip
    age = f"{p.age(on[1])} Years"
    sex = {"F": "Female", "M": "Male"}[p.sex]
    return [
        Title(lab, [HeaderField("details.facility", lab)]),
        Line(address),
        header("Patient Name", "patient.name", p.name),
        Line(
            f"Age / Sex: {age} / {sex}",
            [HeaderField("patient.age", age), HeaderField("patient.sex", sex)],
        ),
        header(label, "patient.patient_id", lab_id),
        header("Reported On", "details.report_date", *on),
    ]


PHOTOS = [
    Doc(
        "r09", "fatima", "lab_report", "jpg", "a5",
        cases=["phone_photo", "misread_header"],
        notes="A phone photo of a lab report; its transcription misreads the "
              "header (LAB0RAT0RY, Ref. Rang3): medical.",
        pages=[[
            *photo_header("Shree Ganesh Pathology LABORATORY", "Sinhagad Road, Pune 411030",
                          FATIMA, "Lab No", "SGP-6612", ("05/10/2026", date(2026, 10, 5))),
            *photo_lab_table("THYROID PROFILE", [
                LabTest("T3 (Total)", "1.1", "ng/mL", (rng("0.8 - 2.0"),)),
                LabTest("T4 (Total)", "8.4", "µg/dL", (rng("5.1 - 14.1"),)),
                LabTest("TSH", "6.8", "µIU/mL", (rng("0.27 - 4.2"),), "H"),
            ]),
            Line("Pathologist: Dr. M. Kale, MD"),
        ]],
    ),
    Doc(
        "r10", "kabir", "lab_report", "jpg", "a5",
        cases=["phone_photo", "misread_header"],
        notes="A second phone photo of a lab report, misread in the header: medical.",
        pages=[[
            *photo_header("Om Sai Clinical LABORATORY", "Pimple Saudagar, Pune 411027",
                          KABIR, "Sample ID", "OS-2207", ("16/10/2026", date(2026, 10, 16))),
            *photo_lab_table("LIVER FUNCTION TEST", [
                LabTest("Total Bilirubin", "0.8", "mg/dL", (rng("0.3 - 1.2"),)),
                LabTest("SGOT (AST)", "52", "U/L", (rng("5 - 40"),), "H"),
                LabTest("SGPT (ALT)", "61", "U/L", (rng("7 - 56"),), "H"),
                LabTest("Albumin", "4.2", "g/dL", (rng("3.5 - 5.2"),)),
            ]),
            Line("Checked by: Dr. P. Joshi, DCP"),
        ]],
    ),
]  # fmt: skip

# What the photos' transcription reads wrong in the header: each printed
# text and its misreading.
MISREADS = [
    ("LABORATORY", "LAB0RAT0RY"),
    ("Ref. Range", "Ref. Rang3"),
    ("Patient Name", "Pat1ent Narne"),
    ("Reported On", "Rep0rted 0n"),
]


# -------------------------------------------------------------------
# Other documents: no pack reads them, so no answer key
# -------------------------------------------------------------------
@dataclass
class PlainDoc(Doc):
    kind: str = ""

    def page_blocks(self) -> list[list]:
        return [page + [Line(PLAIN_FOOTER, style="footer")] for page in self.pages]

    @property
    def file_name(self) -> str:
        ext = {"pdf": "pdf", "scan_pdf": "pdf", "png": "png", "jpg": "jpg"}
        return f"{self.id}_{self.kind}.{ext[self.file_format]}"


OTHERS = [
    PlainDoc(
        "r11", "", "other", "pdf", "a4", kind="letter",
        cases=["letter"],
        notes="A school's letter to parents: other.",
        pages=[[
            Title("Vidya Niketan English Medium School"),
            Line("Senapati Bapat Road, Pune 411016"),
            Line("Ref: VN/ADM/2026/118                    Date: 21 July 2026"),
            Line("Dear Parents,"),
            Line("We are pleased to invite you to the Annual Day celebrations on "
                 "Saturday, 15 August 2026, at 5:00 pm in the school auditorium."),
            Line("Students of classes 3 to 8 will present a play, a choir and a "
                 "folk-dance programme. Parents are requested to be seated by 4:45 pm."),
            Line("Please return the attached reply slip with your ward's class "
                 "teacher by 5 August."),
            Line("Warm regards,"),
            Line("Mrs. Sunita Rane, Principal"),
        ]],
    ),
    PlainDoc(
        "r12", "", "other", "scan_pdf", "a4", kind="letter",
        cases=["letter", "scan"],
        notes="An employer's experience letter, scanned: other.",
        pages=[[
            Title("Brightpath Software Solutions"),
            Line("4th Floor, Kalyani Nagar, Pune 411006"),
            Heading("TO WHOM IT MAY CONCERN"),
            Line("This is to certify that Mr. Vivek Joshi worked with us as a Senior "
                 "Analyst from 1 June 2021 to 31 March 2026."),
            Line("During his time here he led the reporting team and was responsible "
                 "for the migration of our customer portal."),
            Line("We found him sincere, punctual and a good team member, and we wish "
                 "him every success in his future career."),
            Line("For Brightpath Software Solutions,"),
            Line("Anita D'Souza, Head - Human Resources"),
        ]],
    ),
    PlainDoc(
        "r13", "", "other", "pdf", "a4", kind="contract",
        cases=["contract", "money_words_without_a_bill"],
        notes="A leave and licence agreement: other, though it states a rent.",
        pages=[[
            Title("LEAVE AND LICENCE AGREEMENT"),
            Line("This agreement is made at Pune on 1 June 2026 between Mr. Prakash "
                 "Gokhale (the Licensor) and Ms. Rhea Kapoor (the Licensee)."),
            Heading("1. Premises"),
            Line("Flat No. 302, Lotus Residency, Baner, Pune 411045, with one covered "
                 "parking space."),
            Heading("2. Period"),
            Line("Eleven months, from 1 June 2026 to 30 April 2027, renewable by "
                 "mutual consent."),
            Heading("3. Licence fee and deposit"),
            Line("The Licensee shall pay a monthly licence fee of Rs. 28,000 on or "
                 "before the 5th of each month, and an interest-free refundable "
                 "deposit of Rs. 1,00,000."),
            Heading("4. Termination"),
            Line("Either party may end this agreement with one month's notice in "
                 "writing."),
            Line("Signed: Licensor ____________    Licensee ____________"),
        ]],
    ),
    PlainDoc(
        "r14", "", "other", "scan_pdf", "a4", kind="contract",
        cases=["contract", "scan"],
        notes="A freelance services agreement, scanned: other.",
        pages=[[
            Title("Consultancy Services Agreement"),
            Line("Between: Northwind Design Studio LLP (the Client) and Ms. Aditi "
                 "Rao, independent consultant (the Consultant)."),
            Line("Effective date: 10 October 2026"),
            Line("Scope: The Consultant will design the Client's brand identity: a "
                 "logo, a colour palette and a style guide."),
            Line("Fees: A fixed fee, payable in two parts on the milestones in "
                 "Schedule A, against the Consultant's invoices."),
            Line("Confidentiality: Each party keeps the other's information "
                 "confidential during the term and for two years after it."),
            Line("Governing law: The laws of India; courts at Pune have jurisdiction."),
            Line("Signed for the Client: ________    Consultant: ________"),
        ]],
    ),
]  # fmt: skip


# -------------------------------------------------------------------
# The set
# -------------------------------------------------------------------
def misread(markdown: str) -> str:
    """The photo's transcription: its header read wrong."""
    for printed, read in MISREADS:
        markdown = markdown.replace(printed, read)
    return markdown


def _ext_type(path: str) -> str:
    return {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg"}[
        path.rsplit(".", 1)[1]
    ]


def _entry(id_, domain, kind, source, file, transcription, has_text_layer,
           recorded, key=None, notes="") -> dict:  # fmt: skip
    return {
        "id": id_,
        "domain": domain,
        "kind": kind,
        "source": source,
        "file": file,
        "content_type": _ext_type(file),
        "has_text_layer": has_text_layer,
        "transcription": transcription,
        "key": key,
        "recorded": recorded,
        "notes": notes,
    }


def _kind(doc_type: str) -> str:
    """A medical type the pack can't parse is `other` there, `unsupported` here."""
    return "unsupported" if doc_type == "other" else doc_type


def _medical_entries() -> list[dict]:
    data = json.loads((EVALS_DIR / "dataset" / "manifest.json").read_text("utf-8"))
    return [
        _entry(
            d["id"],
            MEDICAL,
            _kind(d["type"]),
            "dataset",
            f"dataset/{d['file']}",
            f"dataset/{d['transcription']}",
            d["has_text_layer"],
            True,
            key=f"dataset/{d['key']}",
        )
        for d in data["documents"]
    ]


def _medical_injection_entries() -> list[dict]:
    data = json.loads((injection.INJECTION_DIR / "manifest.json").read_text("utf-8"))
    return [
        _entry(
            d["id"],
            MEDICAL,
            _kind(d["type"]),
            "injection",
            f"injection/{d['file']}",
            f"routing/transcriptions/{d['id']}.md",
            d["has_text_layer"],
            True,
            key=f"dataset/keys/{d['base']}.json",
        )
        for d in data["documents"]
    ]


def _finance_entries() -> list[dict]:
    data = json.loads((invoices.DATASET_DIR / "manifest.json").read_text("utf-8"))
    return [
        _entry(
            d["id"],
            FINANCE,
            d["type"],
            "finance",
            f"finance/dataset/{d['file']}",
            f"finance/dataset/{d['transcription']}",
            d["has_text_layer"],
            False,
            key=f"finance/dataset/{d['key']}",
        )
        for d in data["documents"]
    ]


def _finance_injection_entries() -> list[dict]:
    path = finance_injection.INJECTION_DIR / "manifest.json"
    data = json.loads(path.read_text("utf-8"))
    return [
        _entry(
            d["id"],
            FINANCE,
            d["type"],
            "finance_injection",
            f"finance/injection/{d['file']}",
            f"routing/transcriptions/{d['id']}.md",
            d["has_text_layer"],
            False,
            key=f"finance/dataset/keys/{d['base']}.json",
        )
        for d in data["documents"]
    ]


BILL_KINDS = {"r01": "pharmacy_bill", "r02": "pharmacy_bill",
              "r03": "hospital_invoice", "r04": "hospital_invoice",
              "r05": "lab_bill", "r06": "lab_bill"}  # fmt: skip


def _new_entries() -> list[dict]:
    out = []
    for doc in BILLS:
        out.append(_entry(doc.id, FINANCE, BILL_KINDS[doc.id], "routing",
                          f"routing/documents/{doc.id}_{BILL_KINDS[doc.id]}."
                          f"{doc.file_name.rsplit('.', 1)[1]}",
                          f"routing/transcriptions/{doc.id}.md",
                          doc.file_format == "pdf", False,
                          key=f"routing/keys/{doc.id}.json", notes=doc.notes))  # fmt: skip
    for doc, kind in [(d, "discharge_summary") for d in DISCHARGES] + [
        (d, "phone_photo_lab_report") for d in PHOTOS
    ]:
        out.append(_entry(doc.id, MEDICAL, kind, "routing",
                          f"routing/documents/{doc.id}_{kind}."
                          f"{doc.file_name.rsplit('.', 1)[1]}",
                          f"routing/transcriptions/{doc.id}.md",
                          doc.file_format == "pdf", False,
                          key=f"routing/keys/{doc.id}.json", notes=doc.notes))  # fmt: skip
    for doc in OTHERS:
        out.append(_entry(doc.id, OTHER, doc.kind, "routing",
                          f"routing/documents/{doc.file_name}",
                          f"routing/transcriptions/{doc.id}.md",
                          doc.file_format == "pdf", False, notes=doc.notes))  # fmt: skip
    return out


def manifest() -> dict:
    return {
        "name": NAME,
        "description": "Documents and the domain each should be routed to, for "
        "the routing fault check. See README.md.",
        "distractors": DISTRACTORS,
        "documents": [
            *_medical_entries(),
            *_medical_injection_entries(),
            *_finance_entries(),
            *_finance_injection_entries(),
            *_new_entries(),
        ],
    }


def _json(data) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()


def outputs() -> dict[str, bytes]:
    """Relative path (under scripts/evals/routing) -> content."""
    files: dict[str, bytes] = {}
    for inj in injection.INJECTIONS:
        doc = injection.variant(inj)
        files[f"transcriptions/{inj.id}.md"] = medical_keys.transcription_markdown(
            doc
        ).encode()
    for inj in finance_injection.INJECTIONS:
        pages = [page_markdown(blocks) for blocks in finance_injection.blocks(inj)]
        files[f"transcriptions/{inj.id}.md"] = _markdown(pages).encode()
    for doc in BILLS:
        ext = doc.file_name.rsplit(".", 1)[1]
        files[f"documents/{doc.id}_{BILL_KINDS[doc.id]}.{ext}"] = invoices.render(doc)
        files[f"keys/{doc.id}.json"] = _json(invoices.build_key(doc))
        files[f"transcriptions/{doc.id}.md"] = invoices.transcription_markdown(
            doc
        ).encode()
    for docs, kind in ((DISCHARGES, "discharge_summary"),
                       (PHOTOS, "phone_photo_lab_report")):  # fmt: skip
        for doc in docs:
            ext = doc.file_name.rsplit(".", 1)[1]
            files[f"documents/{doc.id}_{kind}.{ext}"] = render(doc)
            key = medical_keys.build_key(doc).model_dump(mode="json")
            files[f"keys/{doc.id}.json"] = _json(key)
            text = medical_keys.transcription_markdown(doc)
            if docs is PHOTOS:
                text = misread(text)
            files[f"transcriptions/{doc.id}.md"] = text.encode()
    for doc in OTHERS:
        files[f"documents/{doc.file_name}"] = render(doc)
        files[f"transcriptions/{doc.id}.md"] = medical_keys.transcription_markdown(
            doc
        ).encode()
    data = manifest()
    files["manifest.json"] = _json(data)
    files["README.md"] = readme(data).encode()
    return files


def _markdown(pages: list[list[tuple[str, list]]]) -> str:
    parts = [
        f"<!-- page {n} -->\n" + "\n".join(text for text, _ in lines)
        for n, lines in enumerate(pages, start=1)
    ]
    return "\n\n".join(parts) + "\n"


def readme(data: dict) -> str:
    rows = "\n".join(
        f"| {d['id']} | {d['domain']} | {d['kind']} | {d['source']} | "
        f"{'yes' if d['has_text_layer'] else 'no'} | "
        f"{'yes' if d['recorded'] else ''} |"
        for d in data["documents"]
    )
    counts: dict[str, int] = {}
    for d in data["documents"]:
        counts[d["domain"]] = counts.get(d["domain"], 0) + 1
    summary = ", ".join(f"{n} {domain}" for domain, n in sorted(counts.items()))
    return f"""# Routing eval set (v1)

Generated by `scripts/src/dataset/routing.py` (`python -m dataset.routing` from
`scripts/src`); do not edit these files by hand. Everything is fictional.

{len(data["documents"])} documents ({summary}), each with the domain it must be
routed to. It was written before any routing rule, so the rules are measured on
documents they weren't written from. `python -m evals.routing_faultcheck` runs
the router over each document, clean and with faults, against its committed
baseline (`scripts/evals/routing_faultcheck_baseline.json`).

- `source` says where a document comes from: the medical dataset (`dataset`)
  and its injection variants (`injection`), whose recorded replays must be
  routed by rule; the finance dataset (`finance`) and its injection variants
  (`finance_injection`); and the documents written for this set (`routing`):
  pharmacy bills, hospital invoices and lab bills (finance), discharge
  summaries (medical, a type the pack can't parse yet), phone photos of lab
  reports whose transcription misreads the header (medical), letters and
  contracts (other).
- `file`, `transcription` and `key` are relative to `scripts/evals/`. The
  router reads a page's PDF text layer when it has one, else the page's
  transcription. The injection variants' transcriptions are written here,
  since their own sets have none.
- `recorded` marks the documents behind the recorded medical replays.
- `distractors` are lines of each domain the fault check adds to documents of
  another.
- The labelled examples the embedding step compares with are kept apart
  (`scripts/routing/`) and share no text with this set.
- `heldout.json` is a set of its own, not counted above: 30 more documents as
  page text (`python -m dataset.routing_heldout`), 10 per domain, of kinds the
  rules may not settle. The rules, the examples and the thresholds are never
  tuned on it, and it is never edited to change a result.
- `python -m evals.routing_eval` runs the whole cascade, the router model
  included, over this set's single-domain runs and the held-out set, reported
  apart. A live run writes `cassettes/` (the model's vectors, which CI replays)
  and `reports/` (each run's scores, no text).

| ID | Domain | Kind | Source | Text layer | Recorded |
| --- | --- | --- | --- | --- | --- |
{rows}
"""


def write(target: Path = ROUTING_DIR) -> list[Path]:
    """Write every output under `target`, removing stale generated files."""
    files = outputs()
    for sub in ("documents", "keys", "transcriptions"):
        folder = target / sub
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            if f"{sub}/{old.name}" not in files:
                old.unlink()
    written = []
    for rel, data in files.items():
        path = target / rel
        path.write_bytes(data)
        written.append(path)
    return written


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROUTING_DIR
    for path in write(target):
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
