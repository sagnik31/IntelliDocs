"""Exhaustive offline CI matrix. See docs/adr/0009-measured-evals.md.

The reviewed manifest fixes the denominator. A file counts only when its
actual unit finishes and ReplayClient consumes every recorded request.
"""

import argparse
import copy
import json
import os
import sys
import uuid
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import anyio

import llm
from evals import (
    chat_eval,
    finance_repair,
    finance_repair_cases,
    finance_run,
    history,
    injection,
    mcp_replay,
    overview,
    progress,
    repair,
    repair_cases,
    replay_baseline,
    routing_eval,
    routing_replay_check,
    run,
    trajectory,
)
from evals.cassettes import replay_observer

ROOT = run.CASSETTE_DIR.parent
ROOTS = ("cassettes", "finance/cassettes", "routing/cassettes")
PACKS = ("medical", "finance")
COMMON = ("e2e", "injection", "chat", "overview", "repair", "mcp")
SUITES = {f"{pack}-{stage}" for pack in PACKS for stage in COMMON} | {
    "medical-vision",
    "medical-reasoning",
    "medical-chat_mixed",
    "routing",
}


def suite(path):
    parts = path.parts
    if parts[0] == "routing":
        return "routing"
    pack = "finance" if parts[0] == "finance" else "medical"
    rest = parts[parts.index("cassettes") + 1 :]
    stage = "e2e" if len(rest) == 2 else rest[0]
    return f"{pack}-{stage}"


def unit(path):
    if suite(path) == "routing" or suite(path).endswith(("chat", "chat_mixed", "mcp")):
        return path.stem
    model = path.parent.name.replace("_", ":")
    if suite(path).endswith("repair"):
        return progress.unit_id(model, path.parts[-3], path.stem)
    return progress.unit_id(model, path.stem)


def inventory(root=ROOT):
    expected = {}
    for line in (root / "recordings.txt").read_text(encoding="utf8").splitlines():
        n, name = line.split()
        path = Path(name)
        if path in expected or int(n) < 0:
            raise ValueError(f"invalid inventory row {name}")
        expected[path] = int(n)
    actual = {
        p.relative_to(root)
        for base in ROOTS
        for p in (root / base).rglob("*")
        if p.is_file()
    }
    if actual != expected.keys():
        raise ValueError(
            f"missing={sorted(expected.keys() - actual)} unexpected={sorted(actual - expected.keys())}"
        )
    if {suite(p) for p in expected} != SUITES:
        raise ValueError("unexpected or missing suite")
    return expected


def check_exclusions(root=ROOT):
    medical = root / "stale_recordings.json"
    if not medical.exists():
        raise ValueError("missing stale-recording policy")
    for path in root.rglob("stale_recordings.json"):
        for key, rows in json.loads(path.read_text(encoding="utf8")).items():
            if key in {"recorded", "stale_since", "why", "to_clear"} and isinstance(
                rows, str
            ):
                continue
            if not isinstance(rows, dict) or any(ids != [] for ids in rows.values()):
                raise ValueError(f"stale exclusions in {path}: {key}")


def builds():
    models = [llm.PRIMARY_MODEL, llm.FALLBACK_MODEL]
    result = {}
    for directory in [history.HISTORY_DIR, finance_run.HISTORY_DIR]:
        found = run.replay_digests(models, {}, directory)
        if not found or set(found) != set(models) or (result and result != found):
            raise ValueError("missing or inconsistent live model digests")
        result.update(found)
    routing = json.loads(
        (ROOT / "routing/reports/2026-12-11-all-minilm.json").read_text(encoding="utf8")
    )
    result[routing["model"]] = routing["digest"]
    return result


class Coverage:
    def __init__(self, expected, digests):
        self.expected = expected
        self.digests = digests
        self.clients = {}
        self.completed = {}
        self.stale = set()
        self.live = 0
        self.misses = 0
        self.errors = []
        self.current = None

    def list(self):
        return SimpleNamespace(models=[])

    def chat(self, **kwargs):
        self.live += 1
        raise RuntimeError("live provider disabled")

    embed = chat

    def opened(self, client):
        p = client.cassette.source.resolve().relative_to(ROOT.resolve())
        if p not in self.expected or p in self.clients:
            raise ValueError(f"unexpected or repeated cassette {p}")
        self.clients[p] = client
        self.current = p
        if len(client.cassette.entries) != self.expected[p]:
            self.stale.add(p)
            raise ValueError(f"{p}: entry count changed")
        for e in client.cassette.entries:
            if not e.digest or e.digest != self.digests.get(e.model):
                self.stale.add(p)
                raise ValueError(f"{p}: incompatible model digest")

    def miss(self, client, key, why):
        path = client.cassette.source.resolve().relative_to(ROOT.resolve())
        self.stale.add(path)
        self.misses += 1
        prior = client.cassette.entries
        if client.matched < len(prior):
            old = prior[client.matched]
            changed = [
                k
                for k in ("model", "prompt", "input", "options")
                if getattr(old, k) != getattr(key, k)
            ]
            if changed:
                why = "changed " + ", ".join(changed)
        print(
            f"MISS {path} request {client.matched + 1} {key.request}: {why}",
            file=sys.stderr,
        )

    def finished(self, name, data, end):
        p = self.current
        if not p or unit(p) != name or p in self.completed:
            raise ValueError(f"unexpected completion {name} for {p}")
        if self.clients[p].matched != self.expected[p]:
            self.stale.add(p)
            raise ValueError(f"{p}: unconsumed requests")
        fields = (
            "outcome",
            "status",
            "turns",
            "attempts",
            "repairs",
            "repaired",
            "unsafe_after",
            "passed",
            "score",
        )
        self.completed[p] = {
            "matched": self.clients[p].matched,
            "end": end,
            **{k: data[k] for k in fields if k in data},
        }
        self.current = None

    def report(self, out):
        lines = []
        valid = self.completed.keys() - self.stale
        for name in sorted(SUITES):
            paths = {p for p in self.expected if suite(p) == name}
            matched = sum(self.clients[p].matched for p in paths & self.clients.keys())
            lines.append(
                f"{name} {len(paths & valid)}/{len(paths)} files, {matched} requests"
            )
        skipped = self.expected.keys() - self.clients.keys()
        for path in sorted(self.expected.keys() - valid):
            lines.append(
                f"{path}: "
                + (
                    "skipped"
                    if path in skipped
                    else "stale"
                    if path in self.stale
                    else "unfinished"
                )
            )
        matched = sum(c.matched for c in self.clients.values())
        lines.extend(self.errors)
        lines.append(
            f"Verified {len(valid)}/{len(self.expected)} files, {matched}/{sum(self.expected.values())} matched, stale {len(self.stale)}, skipped {len(skipped)}, missing requests {self.misses}, missing files 0, unexpected files 0, live {self.live}"
        )
        summary = "\n".join(lines)
        print(summary)
        (out / "coverage.json").write_text(
            json.dumps({p.as_posix(): v for p, v in self.completed.items()}, indent=2),
            encoding="utf8",
        )
        if dest := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(dest, "a", encoding="utf8") as f:
                print("    " + summary.replace("\n", "\n    "), file=f)
        return int(bool(self.errors or self.live or self.expected.keys() != valid))


def repairs(finance, paths, execute):
    source = finance_repair_cases if finance else repair_cases
    runner = finance_repair.runner() if finance else repair.Runner()
    root = finance_repair.CASSETTE_DIR if finance else repair.CASSETTE_DIR
    core = repair.select("core", None, source)
    core_ids = {c.id for c in core}
    extras = defaultdict(list)
    for p in paths:
        if p.stem not in core_ids:
            extras[(p.parent.name.replace("_", ":"), p.parts[-3])].append(p.stem)
    # Rebuild once, checking each fingerprint before sharing independent copies
    # across the two models and variants.
    cases = source.load()
    needed = {p.stem for p in paths}
    parsed = {}
    for c, case in source._walk(source.DATASET_DIR):
        if c.id in needed:
            if c.fingerprint != cases[c.id].fingerprint:
                raise ValueError(f"{c.id}: changed repair input")
            parsed[c.id] = case
        if parsed.keys() == needed:
            break
    if parsed.keys() != needed:
        raise ValueError(f"missing repair inputs {needed - parsed.keys()}")
    runner = replace(runner, case_parse=lambda k: copy.deepcopy(parsed[k]))

    def replay(args):
        options = repair.parser_for("repair", source.SUBSETS, root).parse_args(args)
        return repair.execute(
            options, repair.select(options.subset, options.cases, source), runner
        )

    execute(replay, [])
    for (model, variant), ids in extras.items():
        execute(
            replay,
            ["--model", model, "--variant", variant, "--cases", ",".join(ids)],
            suffix=f"-{model.replace(':', '_')}-{variant}",
        )


def require_report(dest):
    path = next(
        (dest / f for f in ("report.json", "results.json") if (dest / f).is_file()),
        None,
    )
    if not path:
        raise ValueError(f"missing report {dest.name}")
    report = json.loads(path.read_text(encoding="utf8"))
    if not report or report.get("not_measured") or report.get("calls", None):
        raise ValueError(f"incomplete or live report {dest.name}")


def matrix(out, coverage):
    def execute(main, args, suffix=""):
        dest = out / (name + suffix)
        code = main(
            [
                "--replay",
                *args,
                "--out",
                str(dest),
                "--label",
                "verify-" + uuid.uuid4().hex,
            ]
        )
        if code:
            coverage.errors.append(f"{dest.name} failed ({code})")
            return
        require_report(dest)

    def check(name, code):
        if code:
            coverage.errors.append(f"{name} failed ({code})")

    for name in sorted(SUITES):
        paths = [p for p in coverage.expected if suite(p) == name]
        llm._client = coverage
        print(f"Checking {name}", flush=True)
        try:
            if name == "routing":
                code = routing_eval.main(["--replay"])
                if not code:
                    coverage.finished(paths[0].stem, {}, "passed")
                check(name, code)
                continue
            pack, stage = name.split("-")
            finance = pack == "finance"
            args = ["--pack", pack]
            if stage == "mcp":
                check(name, anyio.run(mcp_replay.replay, finance, coverage, out / name))
                if not (out / name / "results.json").is_file():
                    raise ValueError("missing MCP rescore")
            elif stage == "repair":
                repairs(finance, paths, execute)
            elif stage == "chat_mixed":
                execute(chat_eval.main, ["--scope", "mixed"])
            elif stage == "reasoning":
                # The graph stops at its first miss. Continue the other units
                # independently, leaving the original failure in the result.
                execute(run.main, [*args, "--stage", stage])
                for path in paths:
                    if path not in coverage.clients:
                        model, doc = unit(path).split("/")
                        execute(
                            run.main,
                            [*args, "--stage", stage, "--model", model, "--docs", doc],
                            suffix=f"-{path.parent.name}-{doc}",
                        )
            elif stage in ("vision", "e2e"):
                execute(run.main, [*args, "--stage", stage])
            else:
                execute(
                    {"chat": chat_eval, "injection": injection, "overview": overview}[
                        stage
                    ].main,
                    args,
                )
        except Exception as e:
            coverage.errors.append(f"{name} failed: {type(e).__name__} {e}")
    reports = [
        str(out / f"medical-{stage}" / "report.json") for stage in ("e2e", "injection")
    ]
    check("routing assertions", routing_replay_check.main(reports))
    # A pack whose replay failed has no report, and has failed above already.
    if all((out / f"{pack}-e2e" / "report.json").exists() for pack in PACKS):
        check("replay baseline", replay_baseline.check(out))
    if all((out / d / "results.json").exists() for d in trajectory.CHATS.values()):
        check("step baseline", trajectory.check(out))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args(argv).out.resolve()
    out.mkdir(parents=True)
    try:
        check_exclusions()
        coverage = Coverage(inventory(), builds())
    except (ValueError, OSError) as error:
        message = f"Recording inventory failed before replay: {error}"
        print(message, file=sys.stderr)
        if dest := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(dest, "a", encoding="utf8") as f:
                print(message, file=f)
        return 1
    previous, progress_dir = llm._client, progress.RESULTS_DIR
    progress.RESULTS_DIR = out / "progress"
    token = replay_observer.set(coverage)
    try:
        matrix(out, coverage)
    except Exception as e:
        coverage.errors.append(f"{type(e).__name__}: {e}")
    finally:
        replay_observer.reset(token)
        llm._client, progress.RESULTS_DIR = previous, progress_dir
    return coverage.report(out)


if __name__ == "__main__":
    sys.exit(main())
