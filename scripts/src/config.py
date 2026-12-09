import os
import sys

# Resolve paths relative to this config file
# config.py is in <project>/scripts/src/config.py
SRC_DIR = os.path.dirname(os.path.abspath(__file__))  # .../scripts/src
SCRIPTS_DIR = os.path.dirname(SRC_DIR)  # .../scripts

RESOURCE_DIR_ENV = "INTELLIDOCS_RESOURCE_DIR"


def resource_dir(environ=os.environ, frozen=None, executable=None) -> str:
    """
    The folder holding prompt/ and schemas/: INTELLIDOCS_RESOURCE_DIR when set,
    else the folder of a frozen build's executable (PyInstaller moves
    __file__ into its own archive), else scripts/ of the checkout. A set
    value that isn't a folder with prompt/ in it stops the service at
    start-up, rather than at the first document. See
    docs/adr/0014-desktop-release.md.
    """
    value = environ.get(RESOURCE_DIR_ENV, "").strip()
    if value:
        path = os.path.abspath(value)
        if not os.path.isdir(os.path.join(path, "prompt")):
            raise RuntimeError(
                f"{RESOURCE_DIR_ENV} must name a folder that holds prompt/; it doesn't"
            )
        return path
    if getattr(sys, "frozen", False) if frozen is None else frozen:
        return os.path.dirname(os.path.abspath(executable or sys.executable))
    return SCRIPTS_DIR


RESOURCE_DIR = resource_dir()

# Page transcription prompt, for lab reports and prescriptions
EXTRACTION_PROMPT_FILE = os.path.join(RESOURCE_DIR, "prompt", "img", "extract_page.txt")

# Local models served by Ollama. Both read images and text. The primary does
# all the work; the fallback gets the same request when the primary errors or
# runs out of tokens. Environment variables override them (useful for evals).
PRIMARY_MODEL = os.environ.get("INTELLIDOCS_PRIMARY_MODEL", "qwen3.5:4b")
FALLBACK_MODEL = os.environ.get("INTELLIDOCS_FALLBACK_MODEL", "gemma4:e2b")

# The embedding model the router asks when the packs' rules can't place a
# document (pipeline/route.py). Always on Ollama on this machine, in every
# deployment: it reads the document's text. See
# docs/adr/0019-intellidocs-routing-filing-and-folders.md.
ROUTER_MODEL = os.environ.get("INTELLIDOCS_ROUTER_MODEL", "all-minilm")

# Context window per model call. Ollama's default (4096 tokens) is smaller
# than one 200-DPI page image plus the prompt, and Ollama rejects requests
# that do not fit.
NUM_CTX = int(os.environ.get("INTELLIDOCS_NUM_CTX", "16384"))

# Structured JSON log file (observability.configure_logging). Logs hold ids,
# statuses and timings only, never patient content; it is gitignored.
LOG_FILE = os.environ.get(
    "INTELLIDOCS_LOG_FILE", os.path.join(SCRIPTS_DIR, "logs", "intellidocs.jsonl")
)

# ----------------------------------
