"""
The finance pack's routing rules: what in a document's text says it is a
bill. The router (pipeline/route.py) adds up the weights of the rules found
and decides by rule only when this score clears its threshold and no other
domain's comes near. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

Finance is every bill: tax invoices and receipts, pharmacy, hospital and
lab bills included. A bill's structure (a bill or invoice number, a total
in money, a GSTIN that passes its check character) weighs 3 each, so a
bill that names medicines, tests or procedures goes to finance whatever
clinical words it prints; the classify step's invoice and receipt words
(domains/finance/classify.py) weigh 1 or 2. Weights set on the routing
eval set (scripts/evals/routing/).
"""

import re

from domains.finance.derive import gstin_problem
from pipeline.route import Rule, RuleEvidence, score

D = "finance"

_GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]\b")
# An amount of money: a currency before it, or Indian or plain digit
# grouping with paise.
_AMOUNT = r"((rs\.?|₹|inr)\s*[\d,]+(\.\d{2})?|\d{1,3}(,\d{2,3})+\.\d{2}|\d{2,}\.\d{2})"


def _valid_gstin(text: str) -> bool:
    return any(gstin_problem(m.group(0)) is None for m in _GSTIN.finditer(text))


_CELL_START, _CELL_END = r"(?:^|\|)[ \t]*", r"[ \t]*(?:\||$)"

RULES: tuple[Rule, ...] = (
    # A bill's structure.
    Rule(f"{D}.bill_number",
         r"\b(tax\s+)?(invoice|bill|receipt|cash\s+memo)\s*(no|number|#)\b", 3),
    Rule(f"{D}.total_amount",
         r"(^|\|)[ \t]*(grand\s+total|total\s+amount|net\s+(amount|payable)|"
         r"amount\s+payable|total|amount\s+paid)\b[^\n]{0,30}?" + _AMOUNT, 3),
    Rule(f"{D}.valid_gstin", check=_valid_gstin, weight=3),
    # The classify step's words.
    Rule(f"{D}.tax_invoice", r"\btax\s+invoice\b", 2),
    Rule(f"{D}.gstin", r"\bGSTIN\b", 1, case_sensitive=True),
    Rule(f"{D}.hsn_or_sac", r"\b(HSN|SAC)\b", 1, case_sensitive=True),
    Rule(f"{D}.gst_split", r"\b(CGST|SGST|IGST|UTGST)\b", 2, case_sensitive=True),
    Rule(f"{D}.place_of_supply", r"\bplace\s+of\s+supply\b", 2),
    Rule(f"{D}.taxable_value", r"\btaxable\s+(value|amount)\b", 1),
    Rule(f"{D}.receipt", r"\b(receipt|cash\s+memo)\b", 1),
    Rule(f"{D}.received", r"\breceived\s+with\s+thanks\b", 1),
    Rule(f"{D}.payment_mode", r"\b(payment\s+mode|paid\s+by|mode\s+of\s+payment)\b", 1),
    Rule(f"{D}.money_column",
         f"{_CELL_START}(amount|rate|price|mrp|qty|quantity){_CELL_END}", 1),
    Rule(f"{D}.currency", r"(\brs\.?|₹|\binr\b)\s*[\d,]+", 1),
)  # fmt: skip


def routing_rules(text: str) -> RuleEvidence:
    """The finance rules found in a text, and their score."""
    return score(text, RULES)
