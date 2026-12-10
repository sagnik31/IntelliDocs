"""
The core names no domain pack: it imports none and no line of it, comments
and docstrings included, names one, nor a pack's own nouns for its cases
and people (patient, vendor, invoice, clinician): the core speaks of cases,
entities, folders and reviewers. A pack reaches the core only through
the static registry (domains/__init__.py) and the DomainPack protocol. See
docs/adr/0018-domain-packs.md.
"""

import ast
import re
from pathlib import Path

import domains

SRC = Path(__file__).resolve().parents[1] / "src"

CORE_DIRS = (
    "pipeline",
    "record",
    "chat",
    "tools",
    "observability",
    "views",
    "intellidocs_mcp",
)
CORE_FILES = (
    "llm.py",
    "providers.py",
    "model_health.py",
    "document_jobs.py",
    "insights_service.py",
    "config.py",
    "settings.py",
    "replays.py",
    "reset_db.py",
    "domains/base.py",
    "domains/pages_only.py",
    # The generic eval harness; the pack-specific eval modules are not core.
    "evals/cassettes.py",
    "evals/compare.py",
    "evals/history.py",
    "evals/progress.py",
    "evals/routing_faultcheck.py",
    "evals/stats.py",
)

# Every registered pack's name, and the finance pack's earlier one.
PACK_NAMES = sorted({*domains.names(), "invoices"})
WORD = re.compile("|".join(PACK_NAMES), re.IGNORECASE)

# Each entry: (file relative to src, line number) -> why it may name a pack.
# It starts empty; an entry needs the file, the line and a reason.
ALLOWED: dict[tuple[str, int], str] = {}


# A pack's own nouns. An ADR's file name is not matched: it names the
# decision as it was made.
NOUN = re.compile(r"patient|vendor|invoice|clinician", re.IGNORECASE)
ADR_PATH = re.compile(r"docs/adr/[\w.-]+")

_STORED = "a stored record's name, kept so stored records still read"
_MODEL = "text a model is sent, which never changes in a rename"
_OLD_CITE = "an old citation form, still read so that it fails the check"
_SCHEMA = "a description in the exported record schema, kept with its names"
_STATE = "a key of the stored run state and step input"
_MASK = "the mask in stored telemetry"
# Each entry: (file relative to src, line number) -> why it keeps a noun.
NOUN_ALLOWED: dict[tuple[str, int], str] = {
    ("record/common.py", 62): _STORED,
    ("record/common.py", 63): _STORED,
    ("record/common.py", 66): _STORED,
    ("record/common.py", 105): _SCHEMA,
    ("record/common.py", 112): _STORED,
    ("record/findings.py", 16): _SCHEMA,
    ("record/findings.py", 17): _SCHEMA,
    ("pipeline/nodes.py", 952): _STATE,
    ("pipeline/nodes.py", 990): _STATE,
    ("pipeline/state.py", 110): _STATE,
    ("pipeline/state.py", 222): _STATE,
    ("pipeline/state.py", 235): _STATE,
    ("document_jobs.py", 533): _STATE,
    ("observability/decisions.py", 138): "the closed list that keeps names out of"
    " a decision's evidence",
    ("chat/check.py", 166): _MODEL + " (the answer check's retry)",
    ("chat/check.py", 167): _MODEL + " (the answer check's retry)",
    ("tools/answers.py", 32): _OLD_CITE,
    ("tools/answers.py", 34): _OLD_CITE,
    ("tools/record.py", 54): _MODEL + " (a tool's description)",
    ("tools/record.py", 55): _MODEL + " (a tool's description)",
    ("tools/record.py", 80): _MODEL + " (a tool result's field)",
    ("tools/record.py", 87): _MODEL + " (a tool's description)",
    ("tools/record.py", 90): _MODEL + " (a tool's description)",
    ("tools/record.py", 114): _MODEL + " (a tool result's field)",
    ("tools/record.py", 250): _MODEL + " (a tool's description)",
    ("observability/redact.py", 39): _MASK,
    ("observability/redact.py", 73): _MASK,
}


def _nouns(line: str) -> bool:
    return bool(NOUN.search(ADR_PATH.sub("", line)))


def core_files() -> list[Path]:
    found = [p for d in CORE_DIRS for p in sorted((SRC / d).rglob("*.py"))]
    for name in CORE_FILES:
        path = SRC / name
        if path.exists():
            found.append(path)
    return found


def test_the_core_list_names_real_files():
    for d in CORE_DIRS:
        assert (SRC / d).is_dir(), d
    for name in CORE_FILES:
        assert (SRC / name).is_file(), name


def test_the_core_imports_no_pack():
    leaks = []
    for path in core_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):  # lazy imports inside functions count
            if isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                modules = [node.module or ""]
                if node.module == "domains":
                    modules += [f"domains.{a.name}" for a in node.names]
            else:
                continue
            for module in modules:
                parts = module.split(".")
                if parts[0] == "domains" and len(parts) > 1 and parts[1] in PACK_NAMES:
                    rel = path.relative_to(SRC).as_posix()
                    leaks.append(f"{rel}:{node.lineno}: {module}")
    assert not leaks, "core imports a pack:\n" + "\n".join(leaks)


def test_no_core_line_names_a_pack():
    leaks = []
    for path in core_files():
        rel = path.relative_to(SRC).as_posix()
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if WORD.search(line) and (rel, n) not in ALLOWED:
                leaks.append(f"{rel}:{n}: {line.strip()}")
    assert not leaks, "core names a pack:\n" + "\n".join(leaks)


def test_every_allowed_line_still_names_a_pack():
    for (rel, n), reason in ALLOWED.items():
        assert reason, (rel, n)
        lines = (SRC / rel).read_text(encoding="utf-8").splitlines()
        assert n <= len(lines) and WORD.search(lines[n - 1]), (rel, n)


def test_the_check_catches_a_pack_named_in_the_core():
    assert WORD.search("for the Medical pack")
    assert WORD.search("domains.finance.chat")
    assert not WORD.search("a case of any pack")


def test_no_core_line_uses_a_packs_nouns():
    leaks = []
    for path in core_files():
        rel = path.relative_to(SRC).as_posix()
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _nouns(line) and (rel, n) not in NOUN_ALLOWED:
                leaks.append(f"{rel}:{n}: {line.strip()}")
    assert not leaks, "core uses a pack's nouns:\n" + "\n".join(leaks)


def test_every_noun_allowed_line_still_uses_one():
    for (rel, n), reason in NOUN_ALLOWED.items():
        assert reason, (rel, n)
        lines = (SRC / rel).read_text(encoding="utf-8").splitlines()
        assert n <= len(lines) and _nouns(lines[n - 1]), (rel, n)


def test_the_noun_check_skips_only_adr_file_names():
    assert _nouns("the patient's records")
    assert _nouns("a clinician entered")
    assert not _nouns("See docs/adr/0008-patient-data-protection.md.")
    assert not _nouns("a case's entity and its reviewer")
