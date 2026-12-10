"""
The AI service's metrics: its live state, for the API's metrics page, and
an OTLP JSON report every INTERVAL_S beside the spans.

- Histograms (model calls and steps) and the count of model calls are taken
  from the spans as they are exported, so they cover what this process did
  since it started. Routes and filings decided since then, and the queue,
  are counted in the database.
- A metric's attributes are limited to ALLOWED_METRIC_ATTRIBUTES: node,
  status, model, role, kind, outcome. Never an id, a value or a name.
- Names are OpenTelemetry's for model calls (gen_ai.client.*), intellidocs.*
  for the rest.
- A report goes through the exporter's queue to its sinks: a metrics file
  beside the spans file, and /v1/metrics of the same collector.

The page's own counts are the API's, from the metrics_* views.
See docs/adr/0006-durable-traceable-runs.md.
"""

import bisect
import logging
import threading
import time

import model_health

logger = logging.getLogger("intellidocs.metrics")

INTERVAL_S = 60.0

ALLOWED_METRIC_ATTRIBUTES = frozenset(
    {
        "gen_ai.operation.name",
        "gen_ai.provider.name",
        "gen_ai.request.model",
        "gen_ai.token.type",
        "intellidocs.model_role",
        "intellidocs.node",
        "intellidocs.status",
        "intellidocs.kind",
        "intellidocs.outcome",
        "intellidocs.decided_by",
    }
)

# OpenTelemetry's advised bounds, carried on past 82 s: a page read on a CPU
# takes minutes.
DURATION_BOUNDS = [round(0.01 * 2**i, 2) for i in range(18)]
TOKEN_BOUNDS = [4**i for i in range(10)]

CALL_DURATION = "gen_ai.client.operation.duration"
TOKEN_USAGE = "gen_ai.client.token.usage"
STEP_DURATION = "intellidocs.step.duration"
MODEL_CALLS = "intellidocs.model.calls"
_HISTOGRAMS = {
    CALL_DURATION: ("s", DURATION_BOUNDS),
    TOKEN_USAGE: ("{token}", TOKEN_BOUNDS),
    STEP_DURATION: ("s", DURATION_BOUNDS),
}

# The breaker's state as a gauge's value.
BREAKER_VALUES = {
    model_health.CLOSED: 0,
    model_health.HALF_OPEN: 1,
    model_health.OPEN: 2,
}

CUMULATIVE = 2  # OTLP's AGGREGATION_TEMPORALITY_CUMULATIVE


def _attributes(attrs: dict) -> list[dict]:
    """OTLP attributes; keys outside ALLOWED_METRIC_ATTRIBUTES are dropped."""
    return [
        {"key": k, "value": {"stringValue": str(v)}}
        for k, v in attrs.items()
        if k in ALLOWED_METRIC_ATTRIBUTES and v is not None
    ]


def _seconds(span: dict) -> float:
    return (int(span["endTimeUnixNano"]) - int(span["startTimeUnixNano"])) / 1e9


class Registry:
    """What this process counted from its spans since it started."""

    def __init__(self, started: float | None = None):
        self.started = time.time() if started is None else started
        self._lock = threading.Lock()
        # (metric, attributes) -> [bucket counts, count, sum]
        self._histograms: dict[tuple, list] = {}
        self._calls: dict[tuple, int] = {}

    def _record(self, name: str, attrs: dict, value: float) -> None:
        bounds = _HISTOGRAMS[name][1]
        key = (name, tuple(sorted(attrs.items())))
        h = self._histograms.setdefault(key, [[0] * (len(bounds) + 1), 0, 0.0])
        # A bucket holds the values up to and including its bound.
        h[0][bisect.bisect_left(bounds, value)] += 1
        h[1] += 1
        h[2] += value

    def observe(self, spans: list[dict]) -> None:
        """Count a batch of spans (export.span's shape)."""
        with self._lock:
            for s in spans:
                a = {
                    x["key"]: next(iter(x["value"].values()))
                    for x in s.get("attributes", ())
                }
                if "gen_ai.request.model" in a:
                    self._observe_call(a, _seconds(s))
                elif "intellidocs.node" in a:
                    step = {
                        k: a[k]
                        for k in ("intellidocs.node", "intellidocs.status")
                        if k in a
                    }
                    self._record(STEP_DURATION, step, _seconds(s))

    def _observe_call(self, a: dict, seconds: float) -> None:
        call = {
            k: v for k, v in a.items() if k.startswith("gen_ai.") and "usage" not in k
        }
        self._record(CALL_DURATION, call, seconds)
        for kind in ("input", "output"):
            tokens = a.get(f"gen_ai.usage.{kind}_tokens")
            if tokens is not None:
                self._record(
                    TOKEN_USAGE, {**call, "gen_ai.token.type": kind}, int(tokens)
                )
        key = tuple(
            (k, a[k])
            for k in (
                "gen_ai.request.model",
                "intellidocs.model_role",
                "intellidocs.status",
            )
            if k in a
        )
        self._calls[key] = self._calls.get(key, 0) + 1

    def metrics(self, now: float) -> list[dict]:
        """The counted metrics, as OTLP metrics."""
        times = _times(now, self.started)
        out = []
        with self._lock:
            for name, (unit, bounds) in _HISTOGRAMS.items():
                points = [
                    {
                        "attributes": _attributes(dict(attrs)),
                        **times,
                        "count": str(count),
                        "sum": total,
                        "bucketCounts": [str(b) for b in buckets],
                        "explicitBounds": bounds,
                    }
                    for (n, attrs), (buckets, count, total) in self._histograms.items()
                    if n == name
                ]
                if points:
                    out.append(
                        {
                            "name": name,
                            "unit": unit,
                            "histogram": {
                                "aggregationTemporality": CUMULATIVE,
                                "dataPoints": points,
                            },
                        }
                    )
            calls = [(dict(k), n) for k, n in self._calls.items()]
        if calls:
            out.append(counter(MODEL_CALLS, calls, now, self.started))
        return out


def _times(now: float, started: float | None = None) -> dict:
    out = {"timeUnixNano": str(int(now * 1e9))}
    if started is not None:
        out["startTimeUnixNano"] = str(int(started * 1e9))
    return out


def _points(values, now, started=None) -> list[dict]:
    return [
        {"attributes": _attributes(a), **_times(now, started), "asInt": str(int(v))}
        for a, v in values
    ]


def counter(name: str, values, now: float, started: float) -> dict:
    """A count that only grows, from (attributes, value) pairs."""
    return {
        "name": name,
        "unit": "1",
        "sum": {
            "aggregationTemporality": CUMULATIVE,
            "isMonotonic": True,
            "dataPoints": _points(values, now, started),
        },
    }


def gauge(name: str, values, now: float, unit: str = "1") -> dict:
    """A value as it is now, from (attributes, value) pairs."""
    return {
        "name": name,
        "unit": unit,
        "gauge": {"dataPoints": _points(values, now)},
    }


def database_metrics(cur, now: float, started: float) -> list[dict]:
    """The queue now, and the routes and filings decided since `started`."""
    cur.execute(
        "SELECT kind, status, count(*),"
        " COALESCE(extract(epoch FROM now() - min(created_at)), 0)"
        " FROM jobs WHERE status IN ('queued', 'running') GROUP BY kind, status"
    )
    found = {(kind, status): (n, age) for kind, status, n, age in cur.fetchall()}
    kinds = ("process", "recheck")
    out = [
        gauge(
            "intellidocs.queue.jobs",
            [
                (
                    {"intellidocs.kind": k, "intellidocs.status": s},
                    found.get((k, s), (0, 0))[0],
                )
                for k in kinds
                for s in ("queued", "running")
            ],
            now,
        ),
        gauge(
            "intellidocs.queue.oldest_age",
            [
                ({"intellidocs.kind": k}, found.get((k, "queued"), (0, 0))[1])
                for k in kinds
            ],
            now,
            "s",
        ),
    ]
    cur.execute(
        "SELECT kind, outcome, decided_by, count(*) FROM decisions"
        " WHERE created_at >= to_timestamp(%s) GROUP BY kind, outcome, decided_by"
        " ORDER BY kind, outcome, decided_by",
        (started,),
    )
    rows = cur.fetchall()
    for kind, name in (
        ("route", "intellidocs.routes"),
        ("file", "intellidocs.filings"),
    ):
        values = [
            ({"intellidocs.outcome": outcome, "intellidocs.decided_by": by}, n)
            for k, outcome, by, n in rows
            if k == kind
        ]
        if values:
            out.append(counter(name, values, now, started))
    return out


def breaker_metrics(now: float) -> list[dict]:
    models = model_health.snapshot()["models"]
    if not models:
        return []
    return [
        gauge(
            "intellidocs.model.breaker.state",
            [
                ({"gen_ai.request.model": m}, BREAKER_VALUES[b["state"]])
                for m, b in sorted(models.items())
            ],
            now,
        )
    ]


def otlp(metrics: list[dict], service: str) -> dict:
    """The OTLP/JSON export request for metrics."""
    name = {"key": "service.name", "value": {"stringValue": service}}
    return {
        "resourceMetrics": [
            {
                "resource": {"attributes": [name]},
                "scopeMetrics": [
                    {"scope": {"name": "intellidocs"}, "metrics": metrics}
                ],
            }
        ]
    }


def report(exporter, connect, service: str) -> None:
    """Queue one report. Without the database it holds the rest."""
    now = time.time()
    registry = exporter.metrics
    found = registry.metrics(now) + breaker_metrics(now)
    for name, n in (("dropped", exporter.dropped), ("failed", exporter.failed)):
        found.append(
            counter(f"intellidocs.export.{name}", [({}, n)], now, registry.started)
        )
    try:
        with connect() as conn, conn.cursor() as cur:
            found += database_metrics(cur, now, registry.started)
    except Exception:
        logger.warning(
            "metrics without the database",
            extra={"obs": {"event": "metrics_database_failed"}},
        )
    exporter.submit_metrics(otlp(found, service))


class Reporter:
    """A thread that queues a report every `interval` seconds."""

    def __init__(self, exporter, connect, service: str, interval: float = INTERVAL_S):
        self._args = (exporter, connect, service)
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="metrics-report", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                report(*self._args)
            except Exception:
                logger.warning(
                    "metrics report failed",
                    extra={"obs": {"event": "metrics_report_failed"}},
                )


def live(worker, exporter) -> dict:
    """
    The service's state now: each model's breaker, what the job worker is
    doing (off when this process runs none) and the exporter's queue.
    """
    return {
        "breakers": [
            {
                "model": model,
                "state": b["state"],
                "consecutive_failures": b["consecutive_failures"],
                "retry_in_s": b["retry_in_s"],
            }
            for model, b in sorted(model_health.snapshot()["models"].items())
        ],
        "worker": {
            "state": (
                "off" if worker is None else "running" if worker.running else "idle"
            ),
            "job": worker.running if worker is not None else None,
        },
        "exporter": (
            {
                "queued": exporter.queue.qsize(),
                "dropped": exporter.dropped,
                "failed": exporter.failed,
            }
            if exporter is not None
            else None
        ),
    }
