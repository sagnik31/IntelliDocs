"""docs/checks.md lists every review code with the reason a reviewer reads."""

import re
from pathlib import Path

from pipeline.signals import SIGNALS

PAGE = Path(__file__).parents[2] / "docs" / "checks.md"


def test_the_checks_page_lists_every_code_with_its_reason():
    rows = re.findall(
        r"^\| ((?:LC|OP|MJ)-\w+) \| (.+) \|$", PAGE.read_text("utf-8"), re.M
    )
    assert len(rows) == len(dict(rows)), "a code is listed twice"
    assert dict(rows) == {s.id: s.reason for s in SIGNALS.values()}
