"""
W3C trace context: the `traceparent` header the Go API sends with every call
to the AI service, so the work a call starts (a document's job and its run,
a chat question, a summary build) joins the API request's trace as a child
of the API's span. A request without one (tests, the eval runner, the MCP
server) starts a new trace, as before.

    traceparent: 00-<trace id, 32 hex>-<parent span id, 16 hex>-<flags, 2 hex>

The context is passed explicitly (an argument, a column on the job or the
chat turn), never through a context variable: the work runs on other
threads than the request. See docs/adr/0006-durable-traceable-runs.md.
"""

import hashlib
import re
from dataclasses import dataclass

HEADER = "traceparent"
_PATTERN = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")


@dataclass(frozen=True)
class Parent:
    """A parsed traceparent: the trace, the parent span and the flags."""

    trace_id: str
    span_id: str
    flags: str = "01"

    def header(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-{self.flags}"


def parse(value: str | None) -> Parent | None:
    """The traceparent's parts; None for a missing, malformed or all-zero one."""
    m = _PATTERN.match(value or "")
    if m is None or set(m[1]) == {"0"} or set(m[2]) == {"0"}:
        return None
    return Parent(m[1], m[2], m[3])


def span_id_of(row_id) -> str:
    """
    The 8-byte OpenTelemetry span id of a step's or a model call's row: the
    first 16 hex characters of the SHA-256 of its uuid, so it is stable and
    derivable from the rows alone.
    """
    return hashlib.sha256(str(row_id).encode()).hexdigest()[:16]
