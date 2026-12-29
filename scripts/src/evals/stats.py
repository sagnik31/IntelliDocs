"""
Counts with their uncertainty. The dataset is small (a few dozen
documents, a few hundred clinical items), so a rate alone overstates what
it shows: every rate in a report carries its count and a Wilson score
interval.
"""

import statistics
from dataclasses import dataclass
from math import sqrt

# 95% two-sided.
Z = 1.959964


@dataclass(frozen=True)
class Interval:
    hits: int
    total: int
    low: float
    high: float

    @property
    def rate(self) -> float | None:
        return self.hits / self.total if self.total else None

    def text(self) -> str:
        """`hits/total (rate, 95% CI low-high)`, or `0/0` with no total."""
        if not self.total:
            return "0/0"
        return (
            f"{self.hits}/{self.total} ({_pct(self.rate)}, "
            f"95% CI {_pct(self.low)}-{_pct(self.high)})"
        )

    def as_dict(self) -> dict:
        return {
            "hits": self.hits,
            "total": self.total,
            "rate": self.rate,
            "low": self.low,
            "high": self.high,
        }


def wilson(hits: int, total: int, z: float = Z) -> Interval:
    """
    The Wilson score interval for hits out of total. Unlike rate +- error,
    it stays inside 0-1 and is still informative at 0 or total hits: 0 of
    104 gives an upper bound near 3.6%, not 0%.
    """
    if not 0 <= hits <= total:
        raise ValueError(f"need 0 <= hits <= total, got {hits} of {total}")
    if total == 0:
        return Interval(0, 0, 0.0, 1.0)
    p = hits / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    half = z * sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return Interval(hits, total, max(0.0, centre - half), min(1.0, centre + half))


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def median(values) -> float:
    return statistics.median(values)


def p90(values) -> float:
    """
    The 90th percentile by nearest rank: the smallest value that at least 90%
    of them don't exceed. It is always one of the values; interpolating
    instead can give more than the largest of a handful.
    """
    ordered = sorted(values)
    return ordered[-(-len(ordered) * 90 // 100) - 1]


def spread(values) -> dict:
    """
    The median and 90th percentile of times or token counts, over those that
    were recorded. None and 0 both mean none was (no model answers in no
    time): they are counted as missing, never as fast.
    """
    values = list(values)
    held = [v for v in values if v]
    return {
        "median": median(held) if held else None,
        "p90": p90(held) if held else None,
        "counted": len(held),
        "missing": len(values) - len(held),
    }


def spread_text(found: dict, unit: str, digits: int = 0) -> str:
    if not found["counted"]:
        return f"{unit} not recorded"
    text = (
        f"{found['median']:,.{digits}f} median, {found['p90']:,.{digits}f} p90 {unit}"
    )
    if found["missing"]:
        text += f" ({found['missing']} with none recorded, left out)"
    return text
