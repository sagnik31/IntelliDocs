"""
The prompts the pipeline's nodes send, by name. The name and the text's
hash are recorded on every step that uses one (Step.set_prompt), so a
change to a prompt file shows up in the runs it affected.

The core has one prompt of its own, the page transcription; every other
is a domain pack's (its classify, parse and repair prompts), looked up by
name across the packs, whose names never clash (a test checks). See
docs/adr/0018-domain-packs.md.
"""

from functools import cache
from pathlib import Path

import config
import domains

PROMPT_DIR = Path(config.RESOURCE_DIR) / "prompt"

FILES = {
    "extract_page": Path(config.EXTRACTION_PROMPT_FILE),
}


def all_files() -> dict[str, Path]:
    """Every prompt file by name: the core's, then each pack's."""
    found = dict(FILES)
    for pack in domains.packs().values():
        found.update(pack.prompt_files)
    return found


def prompt_file(name: str) -> Path:
    """Where a prompt of that name is: the core's, or a pack's."""
    if name in FILES:
        return FILES[name]
    for pack in domains.packs().values():
        if name in pack.prompt_files:
            return pack.prompt_files[name]
    raise KeyError(name)


def pack_of_prompt(name: str):
    """The pack whose prompt this is (a step's stored name names it)."""
    base = name.split("+")[0]
    for pack in domains.packs().values():
        if base in pack.prompt_files:
            return pack
    raise KeyError(name)


@cache
def prompt(name: str) -> str:
    """A prompt's text. Read once per process; a changed file needs a restart."""
    return prompt_file(name).read_text(encoding="utf-8")


# -------------------------------------------------------------------
# Page transcription request
# -------------------------------------------------------------------
# The model ends each page with this line; generation stops there (Ollama's
# stop option), and nothing after it is kept.
END_MARKER = "[[END_OF_PAGE]]"
# Hard cap so a model stuck in a repetition loop cannot run forever; a real
# report page needs far fewer tokens. A page that hits it is capped (LC-02).
MAX_TOKENS_PER_PAGE = 4096


def transcription_messages(image_bytes: bytes, system_prompt: str) -> list[dict]:
    """The request that transcribes one page image."""
    return [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                "Transcribe this page following your instructions. "
                f"At the very end, output {END_MARKER} on its own line, then stop."
            ),
            "images": [image_bytes],
        },
    ]
