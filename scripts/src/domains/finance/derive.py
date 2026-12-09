"""
Values code computes from an invoice's printed text, never the model: an
amount from its printed form, a tax rate, a date, a normalised GSTIN, its
check character and its state. See docs/adr/0003-printed-and-derived-values.md.

Each reader returns None when the text isn't exactly one value of its
kind: a value it can't read is left for a person, never guessed.

- Amounts: Indian or international digit grouping ("1,23,456.50" and
  "123,456.50" are both 123456.50), with or without a currency mark
  ("Rs.", "Rs", "INR", "₹") and a sign ("-0.40", "(-) 0.40", "(0.40)").
  Amounts written in words are never read as numbers.
- Currency: an invoice's amounts are in rupees unless it prints another
  currency; amounts in different currencies are never added together.
- Rates: one number followed by "%".
- Dates: day first (DD/MM/YYYY, DD-MM-YYYY, DD.MM.YYYY), or a day, a
  month's name and a four-digit year ("05 Dec 2026", "5-December-2026").
  Two-digit years and impossible dates are not read.
- GSTIN: 15 characters once spaces are removed and letters upper-cased;
  the format is two digits of state code, a PAN (five letters, four
  digits, a letter), an entity character, "Z" and a check character.
"""

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# -------------------------------------------------------------------
# Amounts and rates
# -------------------------------------------------------------------
_CURRENCY = re.compile(r"^(?:₹|rs\.?|inr)\s*", re.IGNORECASE)
_GROUPED = re.compile(
    r"^\d{1,3}(?:,\d{2})*,\d{3}(?:\.\d+)?$|^\d{1,3}(?:,\d{3})+(?:\.\d+)?$"
)
_PLAIN = re.compile(r"^\d+(?:\.\d+)?$")
CENT = Decimal("0.01")


_RUPEES = re.compile(r"^(?:₹|rs\.?|inr|rupees?|indian\s+rupees?)$", re.IGNORECASE)


def currency_code(text: str | None) -> str:
    """
    The currency an invoice's amounts are in: "INR" when none is printed
    or the printed one is the rupee, else the printed text, upper-cased
    with its spaces closed ("usd" and "U S D" are both "USD").
    """
    if text is None or not text.strip():
        return "INR"
    if _RUPEES.match(" ".join(text.split())):
        return "INR"
    return "".join(text.split()).upper()


def parse_amount(text: str | None) -> Decimal | None:
    """The amount a printed text states, or None."""
    if text is None:
        return None
    s = " ".join(text.split())
    negative = False
    if s.startswith("(-)"):
        negative, s = True, s[3:].strip()
    elif s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1].strip()
    if s.startswith("-"):
        negative, s = not negative, s[1:].strip()
    elif s.startswith("+"):
        s = s[1:].strip()
    s = _CURRENCY.sub("", s)
    if s.startswith("-"):
        negative, s = not negative, s[1:].strip()
    s = s.removesuffix("/-").strip()
    if not (_PLAIN.match(s) or _GROUPED.match(s)):
        return None
    try:
        value = Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None
    return -value if negative else value


_RATE = re.compile(r"^(?:@\s*)?(\d+(?:\.\d+)?)\s*%$")


def parse_rate(text: str | None) -> Decimal | None:
    """A percentage printed as one number and "%" ("18%", "@ 9 %"), or None."""
    if text is None:
        return None
    m = _RATE.match(" ".join(text.split()))
    return Decimal(m.group(1)) if m else None


def money(value: Decimal) -> Decimal:
    """An amount to the paisa, rounding half up as invoices do."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


# -------------------------------------------------------------------
# Dates
# -------------------------------------------------------------------
_MONTHS = {
    name: n
    for n, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for name in names
}
_NUMERIC_DATE = re.compile(r"^(\d{1,2})([/.-])(\d{1,2})\2(\d{4})$")
_NAMED_DATE = re.compile(
    r"^(\d{1,2})(?:st|nd|rd|th)?[\s.-]+([A-Za-z]+)[\s.,-]+(\d{4})$"
)


def parse_date(text: str | None) -> date | None:
    """The date a printed text states, day first, or None."""
    if text is None:
        return None
    s = " ".join(text.split())
    m = _NUMERIC_DATE.match(s)
    if m:
        day, month, year = int(m.group(1)), int(m.group(3)), int(m.group(4))
    else:
        m = _NAMED_DATE.match(s)
        if not m or m.group(2).lower() not in _MONTHS:
            return None
        day, month, year = int(m.group(1)), _MONTHS[m.group(2).lower()], int(m.group(3))
    try:
        return date(year, month, day)
    except ValueError:
        return None


# -------------------------------------------------------------------
# GSTIN and states
# -------------------------------------------------------------------
GSTIN_FORMAT = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

# GST state codes (the first two characters of a GSTIN).
STATES = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
}
_BY_NAME = {name.casefold(): code for code, name in STATES.items()}


def normalise_gstin(text: str | None) -> str | None:
    """The printed GSTIN without spaces, upper case; None unless 15 characters."""
    if text is None:
        return None
    s = "".join(text.split()).upper()
    return s if len(s) == 15 else None


def gstin_check_char(first14: str) -> str:
    """The check character the GSTIN scheme computes from the first 14."""
    total = 0
    for i, ch in enumerate(first14):
        product = _CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36]


def gstin_problem(gstin: str | None) -> str | None:
    """Why a normalised GSTIN is not valid (None when it is)."""
    if gstin is None:
        return "not 15 characters"
    if not GSTIN_FORMAT.match(gstin):
        return "not in the GSTIN format"
    if gstin[:2] not in STATES:
        return "an unknown state code"
    if gstin_check_char(gstin[:14]) != gstin[14]:
        return "a wrong check character"
    return None


def state_code(text: str | None) -> str | None:
    """
    A state's code from a printed state or place of supply: a two-digit
    code printed with it ("29-Karnataka", "Karnataka (29)"), else the
    state's name alone. None when it names no state, or two.
    """
    if text is None:
        return None
    codes = set(re.findall(r"(?<!\d)(\d{2})(?!\d)", text))
    if len(codes) == 1:
        code = codes.pop()
        return code if code in STATES else None
    if codes:
        return None
    name = re.sub(r"[^a-z ]", " ", text.casefold())
    name = " ".join(name.replace(" and ", " and ").split())
    found = {c for n, c in _BY_NAME.items() if re.search(rf"\b{re.escape(n)}\b", name)}
    return found.pop() if len(found) == 1 else None
