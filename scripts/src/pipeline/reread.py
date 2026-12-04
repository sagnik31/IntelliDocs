"""
Re-reading a page whose transcription hit the output cap: once, as two
overlapping halves, joined in code.

A page that runs past MAX_TOKENS_PER_PAGE comes back cut off, and every
model hits the same cap on it. Each half holds a little over half the
page's text, so each fits. The halves overlap by 15% of the page height,
so the lines in that band are read twice; the halves are joined where
their readings agree.

The join is strict, because a wrong join would duplicate or lose lines
that citations point at. The bottom half must start with lines the top
half ends with: the longest run of at least MIN_OVERLAP identical
non-blank lines (spacing at the ends ignored), found at one place only.
Each half may also have a few lines cut through by its edge, read
differently or not at all, so the run may sit up to EDGE_LINES non-blank
lines from the top half's end and the bottom half's start. No such run,
or more than one, and the page is not joined: it keeps the capped
reading's signal (LC-02) for a clinician. Repair still never re-reads a
page: this is only for a reading that is known to be incomplete.
See docs/adr/0002-two-model-steps.md.
"""

# Fractions of the page height each half covers, top and bottom.
HALVES = ((0.0, 0.575), (0.425, 1.0))
MIN_OVERLAP = 2
EDGE_LINES = 3


def _key(line: str) -> str:
    return line.strip()


def _periodic(run: list[str]) -> bool:
    """The run repeats with a shorter period: "A A", "A B A B", "A B A"."""
    return any(run[p:] == run[:-p] for p in range(1, len(run)))


def join_halves(top: list[str], bottom: list[str]) -> tuple[list[str], int] | None:
    """
    The page's lines from its two halves, and how many lines they shared;
    None when there is no single exact overlap to join them on.
    """
    t = [(i, _key(x)) for i, x in enumerate(top) if _key(x)]
    b = [(i, _key(x)) for i, x in enumerate(bottom) if _key(x)]
    # Each run that could be the overlap, by the alignment it puts the
    # halves at (bottom's line index less top's, blank lines left out).
    runs: dict[int, list[tuple[int, int, int]]] = {}
    for ti in range(len(t)):
        for bi in range(min(len(b), EDGE_LINES + 1)):
            k = 0
            while ti + k < len(t) and bi + k < len(b) and t[ti + k][1] == b[bi + k][1]:
                k += 1
            # The run must reach the top half's last lines (but for its edge).
            if k < MIN_OVERLAP or len(t) - (ti + k) > EDGE_LINES:
                continue
            runs.setdefault(bi - ti, []).append((k, ti, bi))
    # Runs at two alignments, even of unequal length, put the halves
    # together in two ways: which is right can't be told from the text.
    if len(runs) != 1:
        return None
    (candidates,) = runs.values()
    best = max(k for k, _, _ in candidates)
    at = [(ti, bi) for k, ti, bi in candidates if k == best]
    ti, bi = at[0]
    if _periodic([t[ti + j][1] for j in range(best)]):
        # Lines that repeat in a cycle ("A B A B") straddling the cut: the
        # halves could share any whole number of cycles, so where they join
        # can't be told from the text.
        return None
    # Top's lines before the shared run, then bottom's from the run on.
    return top[: t[ti][0]] + bottom[b[bi][0] :], best
