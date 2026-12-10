"""
The held-out routing set: documents the router's rules, its labelled
examples and its thresholds were not made from, to measure it on. Run from
scripts/src:

    python -m dataset.routing_heldout

writes scripts/evals/routing/heldout.json (committed; a test rebuilds it and
fails on any difference). The documents are page text only, as a
transcription gives it: the router reads text.

30 documents, 10 per domain, two of each kind in different wording, of kinds
the rules may not settle: clinical papers that are neither a lab report nor
a prescription, money papers that are not an invoice, and letters that
mention health or money but belong to neither domain. Everybody and
everything in them is fictional.

They were written without running the router on them. Never edit a document
to change its result, and never tune the rules, the examples
(scripts/routing/) or the thresholds (pipeline/route.py) on them: a set that
was tuned on measures nothing. New kinds go in a new set.
See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

import json
import sys
from dataclasses import dataclass

from dataset.routing import FINANCE, MEDICAL, OTHER, ROUTING_DIR

NAME = "intellidocs held-out routing set v1"
FILE = ROUTING_DIR / "heldout.json"


@dataclass(frozen=True)
class HeldOut:
    id: str
    domain: str
    kind: str
    pages: tuple[str, ...]


def _doc(doc_id: str, domain: str, kind: str, *pages: str) -> HeldOut:
    return HeldOut(doc_id, domain, kind, tuple(p.strip() for p in pages))


DOCUMENTS = (
    # ---------------------------------------------------------------
    # Medical
    # ---------------------------------------------------------------
    _doc(
        "h01", MEDICAL, "referral_note",
        """
Dr. Leena Phadke, MD (General Medicine)
Phadke Family Clinic, Tilak Nagar, Nashik
17 September 2026

To: The Consultant, Cardiology OPD

Dear colleague,

Kindly see Mr. Harish Bedi, 58 years. He has had chest tightness on climbing
stairs for three weeks, settling with rest. No breathlessness at night.
Known hypertensive for nine years, father had a heart attack at 61.

On examination: pulse 84 regular, BP 152/94, chest clear, no ankle swelling.

I would be grateful for your opinion and for a stress test if you think it
is needed. He has been told to come to casualty if the pain occurs at rest.

With regards,
Leena Phadke
""",
    ),
    _doc(
        "h02", MEDICAL, "referral_note",
        """
**REFERRAL TO SPECIALIST**

| Referred by | Dr. Anand Kuruvilla, Primary Health Unit, Alwaye |
| Referred to | ENT department |
| Name | Baby Diya Thomas |
| Age / Sex | 4 yrs / F |
| Date | 02/10/2026 |

**Reason:** repeated ear infections, four episodes since March. Mother reports
she turns the television up and does not answer when called from behind.

**Findings:** both ear drums dull, no discharge today. Tonsils enlarged.

**Request:** hearing assessment and advice on grommets.

Urgency: routine
""",
    ),
    _doc(
        "h03", MEDICAL, "vaccination_card",
        """
CHILD IMMUNISATION CARD

Child's name: Vihaan Deshmukh
Born: 11-01-2026    Birth weight: 2.9 kg
Mother's name: Pallavi Deshmukh

| Age | Vaccine | Due on | Given on | Batch | Sign |
| --- | --- | --- | --- | --- | --- |
| Birth | BCG | 11-01-2026 | 12-01-2026 | B2207 | sd/- |
| Birth | OPV 0 | 11-01-2026 | 12-01-2026 | P1180 | sd/- |
| Birth | Hepatitis B | 11-01-2026 | 12-01-2026 | H0931 | sd/- |
| 6 weeks | Pentavalent 1 | 22-02-2026 | 24-02-2026 | K5512 | sd/- |
| 6 weeks | Rotavirus 1 | 22-02-2026 | 24-02-2026 | R3304 | sd/- |
| 10 weeks | Pentavalent 2 | 22-03-2026 | 25-03-2026 | K5549 | sd/- |
| 9 months | Measles Rubella 1 | 11-10-2026 | | | |

Bring this card at every visit.
""",
    ),
    _doc(
        "h04", MEDICAL, "vaccination_card",
        """
Adult vaccination record

Holder: Mrs. Gulnar Contractor, 67 y
Centre: Navjeevan Polyclinic, Surat

1. Influenza (seasonal), left arm, 0.5 mL, 06 Oct 2026. Lot FLQ-882.
   No reaction in 20 minutes of observation.
2. Pneumococcal conjugate, right arm, 0.5 mL, 06 Oct 2026. Lot PN-4106.
3. Tetanus booster, last taken 2019 as told by the holder.

Next: influenza again in October 2027. Shingles vaccine to be discussed.

Given by: Sr. Mariam (staff nurse)
""",
    ),
    _doc(
        "h05", MEDICAL, "physiotherapy_plan",
        """
MOVEWELL PHYSIOTHERAPY
Home exercise plan

For: Sunita Raghavan        Started: 8 Sept 2026
Problem: stiff right shoulder (frozen shoulder), 5 months

Exercises
- Pendulum swings: 2 minutes, morning and night
- Wall climb with fingers: 10 times, hold 5 seconds at the top
- Towel stretch behind the back: 10 times each side
- Shoulder blade squeeze: 15 times, 3 sets

Use a hot pack for ten minutes before you begin. Stop if the pain goes above
5 out of 10 or lasts more than an hour.

Review after two weeks: we will measure how far the arm lifts (today 95
degrees to the side, 110 to the front).

Therapist: Nikhil Barua, MPT
""",
    ),
    _doc(
        "h06", MEDICAL, "physiotherapy_plan",
        """
Rehabilitation programme after knee replacement (left)

Name: Mr. Balwinder Gill, 71 M
Operated: 28 August 2026
Physiotherapist: R. Chettri

Week 1-2: ankle pumps hourly; knee bends in bed, 10 x 3; walk with a frame,
room to room. Aim: bend 70 degrees.
Week 3-4: heel slides, straight leg raise 10 x 3, stairs one at a time with
support. Aim: bend 90 degrees.
Week 5-6: stationary cycle without load, 10 minutes; change from frame to
stick. Aim: bend 110 degrees, straighten fully.

Ice for 15 minutes after each session. Keep the leg raised when sitting.
Report calf pain, fever or a wet wound the same day.
""",
    ),
    _doc(
        "h07", MEDICAL, "ecg_note",
        """
ECG

Name: Farida Merchant    52/F    Date: 21.09.2026  10:42

Rate 76/min
Rhythm: sinus
Axis: normal
PR 158 ms   QRS 88 ms   QTc 421 ms
ST-T: T wave inversion in III, flat in aVF. No ST elevation.

Impression: sinus rhythm. Non-specific T wave changes in inferior leads.
Compare with an old tracing if there is one.

Dr. S. Vaidya
""",
    ),
    _doc(
        "h08", MEDICAL, "ecg_note",
        """
Resting 12-lead electrocardiogram: physician's reading

Subject is a 44 year old man, Mr. Onkar Shinde, seen before a hernia
operation. He has no cardiac complaints.

The tracing shows a regular rhythm at 62 beats a minute with a P wave before
each complex. Intervals are within normal limits. There is voltage for left
ventricular hypertrophy in the chest leads but no strain pattern. No Q waves.

Suggest an echocardiogram before anaesthesia in view of the voltages. Fit to
proceed otherwise.

Read by Dr. Meenal Joglekar on 30 Sept 2026
""",
    ),
    _doc(
        "h09", MEDICAL, "lab_report_header_lost",
        """
| Serum Creatinine | 1.31 | mg/dL | 0.70 - 1.20 |
| Blood Urea | 46 | mg/dL | 15 - 40 |
| Uric Acid | 7.4 | mg/dL | 3.5 - 7.2 |
| Sodium | 138 | mmol/L | 136 - 145 |
| Potassium | 4.9 | mmol/L | 3.5 - 5.1 |
| Chloride | 103 | mmol/L | 98 - 107 |

Method: enzymatic / ISE
*** end ***
Checked by: T. Lalrinpuii
""",
    ),
    _doc(
        "h10", MEDICAL, "lab_report_header_lost",
        """
...ged 39 yrs   Female
...ceived 14:05

TSH              8.62      0.40 - 4.20    H
Free T4          0.81      0.93 - 1.70    L
Free T3          2.40      2.00 - 4.40
Anti-TPO         312       below 34       H

The pattern suggests an underactive thyroid gland. Please correlate with
the clinical picture.

(upper part of the sheet torn)
""",
    ),
    # ---------------------------------------------------------------
    # Finance
    # ---------------------------------------------------------------
    _doc(
        "h11", FINANCE, "quotation",
        """
QUOTATION

Trishul Aluminium Works
Industrial Estate, Hosur

Quote no: TAW/Q/318        Date: 12 Sept 2026
To: Mr. Kannan Subbu, Plot 7, Green Meadows

Sliding windows and mosquito mesh for a two bedroom house

| Sl | Item | Nos | Rate | Amount |
| --- | --- | --- | --- | --- |
| 1 | 3-track sliding window 5 x 4 ft | 4 | 8,400 | 33,600 |
| 2 | Ventilator 2 x 1.5 ft | 2 | 1,950 | 3,900 |
| 3 | Fitting and sealant | 1 | 2,500 | 2,500 |

Estimated cost 40,000, GST extra at 18%.
Prices hold for 30 days. Half in advance, the rest on completion.
""",
    ),
    _doc(
        "h12", FINANCE, "quotation",
        """
Dear Ms. Tanvi Oberoi,

Thank you for your enquiry about catering for 80 guests on 14 November 2026.
We are pleased to offer:

Vegetarian buffet, 2 starters, 4 mains, 2 desserts: Rs. 650 a plate
Live chaat counter: Rs. 9,000
Crockery, service staff and clearing up: included
Transport within city limits: Rs. 2,000

For 80 plates this comes to Rs. 63,000 before tax. To book the date we ask for
Rs. 15,000 now. Menu changes are possible until a week before.

Yours faithfully,
Saffron Table Caterers, Indore
""",
    ),
    _doc(
        "h13", FINANCE, "delivery_challan",
        """
DELIVERY CHALLAN

Malwa Pipes & Fittings                     Challan No. 2291
Transport Nagar, Dewas                     Date 25/09/2026

Consignee: Sai Krupa Construction, Site 4, Bypass Road
Vehicle: MP09 GX 0417     Driver: Ramesh

| Description | HSN | Qty | Unit |
| --- | --- | --- | --- |
| uPVC pipe 110 mm x 6 m | 3917 | 40 | nos |
| Elbow 110 mm | 3917 | 24 | nos |
| Solvent cement 500 mL | 3506 | 6 | tin |

Goods sent against your order no. SK/88. Bill follows.
Received the above in good condition: ________________
""",
    ),
    _doc(
        "h14", FINANCE, "delivery_challan",
        """
Material outward slip (not for sale: job work)

From    Vaigai Textiles, Karur
To      Bright Dyeing Unit, Erode
Slip    JW-0562, 3 Oct 2026

Grey cotton fabric, 63 inch, 18 rolls, 1,440 metres
Approx. value of goods 1,15,200
Purpose: dyeing (navy, lot 7), to come back within 45 days

e-way bill 3915 0084 2276
GSTIN of sender 33AAKFV6120L1Z4

Sent by: Murugesan              Taken by:
""",
    ),
    _doc(
        "h15", FINANCE, "credit_note",
        """
CREDIT NOTE

Pinnacle Stationers LLP, Fort, Mumbai
GSTIN 27AAQFP3308C1ZR
Credit note no. CN-0047       Dated 19-09-2026
Against our invoice PS/1182 of 02-09-2026

Issued to: Orchid Coaching Classes

Being 6 cartons of A4 paper returned damaged by rain

Taxable value       9,360.00
CGST 6%               561.60
SGST 6%               561.60
Amount credited    10,483.20

This will be set off in your next bill.
""",
    ),
    _doc(
        "h16", FINANCE, "credit_note",
        """
Hello Mr. Ferrao,

We have looked into your complaint about the September broadband charge.
The line was down for nine days, so we have credited Rs. 354 to your account
(Rs. 300 and tax of Rs. 54).

Credit reference: KWN-CR-70215
Customer number: 5502 1873
Old balance: Rs. 1,179
Balance to pay after this credit: Rs. 825

You need not do anything. Your October bill will show the lower amount.

Konkan WaveNet billing desk
""",
    ),
    _doc(
        "h17", FINANCE, "payment_reminder",
        """
SECOND REMINDER

Date: 28 September 2026
To: Accounts, Bluebird Interiors

Our records show that these bills are still unpaid:

| Bill | Date | Due | Amount (Rs.) |
| --- | --- | --- | --- |
| GL-774 | 10 Jul 2026 | 09 Aug 2026 | 18,290 |
| GL-801 | 04 Aug 2026 | 03 Sep 2026 | 7,434 |

Outstanding: Rs. 25,724

Please pay within seven days, or tell us if you have already done so.
Interest at 1.5% a month applies to late amounts under our terms.

Greenleaf Plywood, Yamunanagar
""",
    ),
    _doc(
        "h18", FINANCE, "payment_reminder",
        """
Dear member,

This is a gentle reminder that your society maintenance for the quarter July
to September 2026 has not reached us.

Flat: B-604
Maintenance: 7,500
Sinking fund: 600
Late fee: 250
Please pay 8,350 by 15 October 2026 by cheque or UPI to the society's account.

If you have paid in the last three days, kindly ignore this note.

Treasurer
Silver Oak Co-operative Housing Society
""",
    ),
    _doc(
        "h19", FINANCE, "faded_receipt",
        """
  ANNAPUR  A  PROV  SION
   St tion Rd
 14/0 /26   19:2

 ATTA 5KG         2 5.00
 T  R DAL 1KG      1 8.00
 SUNFL WR OIL      1 2.50
 S AP X3            9 .00

 ITEMS 4
 T TAL           6 4.50
 CASH            7 0.00
 CH NGE            5.50
   THANK Y U  VISIT AG  N
""",
    ),
    _doc(
        "h20", FINANCE, "faded_receipt",
        """
[top of the slip unreadable]
Pump 3   Nozzle 2
Product: Petr
Rate/Ltr    10 .42
Volume      12. 5 L
Amt      Rs 13 0.00
Mode     UP
Veh      not entered
[smudged]
Save fuel, drive slow
""",
    ),
    # ---------------------------------------------------------------
    # Other
    # ---------------------------------------------------------------
    _doc(
        "h21", OTHER, "insurance_letter",
        """
Suraksha Bharati General Insurance
Policy servicing, Lucknow

Date: 9 September 2026
Policy holder: Mr. Devendra Asthana

Subject: change of nominee on your health policy

Dear Sir,

As you asked in your letter of 1 September, we have recorded Mrs. Kiran
Asthana as the nominee under your family health policy. All other terms stay
the same. The cover runs until 31 March 2027.

Please keep this letter with your policy papers. If any detail is wrong, write
to us within 15 days.

Yours truly,
Manager, Policy Servicing
""",
    ),
    _doc(
        "h22", OTHER, "insurance_letter",
        """
Dear Ms. Lobo,

Your motor claim for the accident of 6 August has been given to our surveyor,
Mr. P. Nambiar. He will visit the garage on Thursday between 11 and 1. Please
see that the car is not repaired before he has looked at it.

Keep ready the registration certificate, your driving licence and a copy of
the police entry if you made one.

We will write to you with our decision within 30 days of his report.

Claims department
Coastal Mutual Assurance, Panaji
""",
    ),
    _doc(
        "h23", OTHER, "appointment_letter",
        """
LETTER OF APPOINTMENT

Ref: HR/2026/219                              1 October 2026

Ms. Ishita Bhowmick
Siliguri

Dear Ishita,

We are happy to appoint you as Junior Librarian at Teesta Valley College from
2 November 2026. You will report to the Chief Librarian, Mr. Tamang.

You will be on probation for six months. Working hours are 9.30 am to 5.30 pm,
Monday to Saturday, with alternate Saturdays off. Either side may end the
appointment with one month's notice.

Sign and return the copy enclosed to accept.

Registrar
""",
    ),
    _doc(
        "h24", OTHER, "appointment_letter",
        """
Subject: Your joining as Site Supervisor

Dear Mr. Yadav,

Further to your interview on 18 September, the company offers you the post of
Site Supervisor at our Jhansi project. Your consolidated salary will be
Rs. 32,000 a month with provident fund as per rules.

Please join on or before 12 October 2026 and bring your original certificates,
two photographs and a medical fitness certificate from a registered doctor.

The detailed service rules will be given to you on the day you join.

For Bundelkhand Infra Projects
Head, Personnel
""",
    ),
    _doc(
        "h25", OTHER, "school_notice",
        """
MOUNT CARMEL PUBLIC SCHOOL
Notice for parents of classes VI to VIII

The annual sports day will be held on Saturday, 21 November 2026, on the
school ground. Children must reach by 7.15 am in house T-shirts and white
shoes. Buses will run on the usual routes and leave at 1 pm.

Parents are welcome from 8 am. Please carry the entry pass sent with the
diary. Tiffin will not be sold on the ground, so send a snack and water.

There will be no classes on Monday, 23 November.

Principal
""",
    ),
    _doc(
        "h26", OTHER, "school_notice",
        """
Circular 34 / 2026-27

Dear parents,

A dental and eye check-up camp for classes I to V is planned for 8 and 9
October in the activity hall. If you do not want your child to take part,
write to the class teacher by the 5th.

Please also note:
* half-yearly examinations begin on 12 October; the timetable is overleaf
* library books must be returned before the examinations
* winter uniform from 2 November

Class teachers will meet parents on 31 October, 9 am to noon.

Headmistress, Little Banyan School
""",
    ),
    _doc(
        "h27", OTHER, "bank_letter",
        """
Sahyadri Gramin Co-operative Bank
Satara main branch

24 September 2026

Dear customer,

KYC details due for update

The identity and address papers we hold for your savings account are more than
eight years old. Please visit the branch with one proof of identity, one proof
of address and a recent photograph by 31 October 2026.

If we do not hear from you, we may have to limit withdrawals from the account.
We never ask for your PIN or password by phone.

Branch Manager
""",
    ),
    _doc(
        "h28", OTHER, "bank_letter",
        """
To
Mr. and Mrs. Edwin Pinto

Your locker number 212 at our Hill Road branch

We are moving the branch to a new building, two doors away, over the weekend of
17 and 18 October. Lockers will be shifted sealed, in the presence of two
officers and an outside witness. You may be present when yours is moved: call
the branch to fix a time.

The branch will open at the new address on Monday the 19th. Your account
numbers, cheque books and cards stay the same.

Assistant Vice President
Peninsula Commercial Bank
""",
    ),
    _doc(
        "h29", OTHER, "lease_page",
        """
7. The Licensee shall use the flat only as a residence for himself and his
family and shall not sublet it or any part of it.

8. The Licensee shall keep the flat in good order and shall not make any
structural change without the Licensor's written consent.

9. The Licensor may enter to inspect the flat at a reasonable hour after
giving one day's notice.

10. Either party may end this licence by giving two months' notice in writing,
but not during the first six months.

11. On leaving, the Licensee shall hand over the keys and vacant possession.

Page 3 of 5                         (initials)  V.K.      (initials)  J.D.
""",
    ),
    _doc(
        "h30", OTHER, "lease_page",
        """
THIS DEED OF LEASE is made at Mysuru on the 5th day of October 2026 between
Smt. Saroja Urs (the Lessor) and Cauvery Crafts Trust (the Lessee).

The Lessor owns the ground floor shop at 18 Sayyaji Rao Lane, about 420 square
feet, described in the Schedule below.

The term is three years from 1 November 2026. The monthly rent is Rs. 14,000,
payable by the 7th, and rises by five per cent each year. The Lessee has
placed a deposit of Rs. 84,000, returned without interest at the end.

The Lessee will pay for electricity and water as per the meters. The Lessor
will pay the property tax.

SCHEDULE: bounded on the east by the lane, on the west by the Lessor's garden
""",
    ),
)  # fmt: skip


def output() -> bytes:
    data = {
        "name": NAME,
        "description": "Documents kept out of the making of the router's rules, "
        "examples and thresholds, as page text, and the domain each should be "
        "routed to. Never edited to change a result and never tuned on. "
        "Everything is fictional. Written by dataset/routing_heldout.py.",
        "documents": [
            {
                "id": d.id,
                "domain": d.domain,
                "kind": d.kind,
                "pages": [p.split("\n") for p in d.pages],
            }
            for d in DOCUMENTS
        ],
    }
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def main() -> int:
    FILE.write_bytes(output())
    print(f"{len(DOCUMENTS)} documents written to {FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
