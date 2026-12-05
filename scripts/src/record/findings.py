"""
How the pipeline acts on a check's finding, in every domain pack: the
severity decides the route. See docs/adr/0004-deterministic-checks-decide-routing.md
and docs/adr/0018-domain-packs.md.
"""

from enum import Enum


class Severity(str, Enum):
    """
    How the pipeline acts on a finding:
    - error: the parse output may be wrong, so a repair (re-parse with the
      findings in the prompt) can fix it;
    - flag: the document itself is in doubt (its printed flag disagrees,
      its text layer reads differently, it names another patient), which
      a re-parse can't change: the field goes to a clinician;
    - info: shown in review, no action.
    """

    ERROR = "error"
    FLAG = "flag"
    INFO = "info"
