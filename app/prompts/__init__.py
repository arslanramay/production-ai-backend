"""Versioned prompt files. Prompts ship as files so a change shows up in review like code."""

import hashlib
from dataclasses import dataclass
from importlib.resources import files


@dataclass(frozen=True)
class Prompt:
    text: str
    # A content hash rather than a hand-bumped number: it cannot be forgotten, and the
    # usage log ties every answer to the exact prompt that produced it.
    version: str


def load_prompt(name: str) -> Prompt:
    """Load `app/prompts/<name>.md` and its content hash."""
    text = files(__package__).joinpath(f"{name}.md").read_text(encoding="utf-8").strip()
    return Prompt(text=text, version=hashlib.sha256(text.encode()).hexdigest()[:12])
