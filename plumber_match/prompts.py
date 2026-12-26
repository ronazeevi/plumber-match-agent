"""טעינת פרומפטים לפי הגרסה שרשומה ב-prompts/registry.yaml."""

from dataclasses import dataclass
from pathlib import Path

import yaml

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    text: str


def load_prompt(name: str, version: str | None = None, prompts_dir: Path = PROMPTS_DIR) -> Prompt:
    registry = yaml.safe_load((prompts_dir / "registry.yaml").read_text(encoding="utf-8"))
    entry = registry[name]
    version = version or entry["active"]
    if version not in entry["versions"]:
        raise ValueError(f"unknown version {version!r} for prompt {name!r}")
    text = (prompts_dir / name / f"{version}.md").read_text(encoding="utf-8").strip()
    return Prompt(name, version, text)
