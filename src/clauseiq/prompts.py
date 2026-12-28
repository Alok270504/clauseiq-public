"""Versioned prompt loading.

Prompts live in ``prompts/`` as files, never as string literals in Python, and each
declares a version in its header. Every artifact records the version that produced it, so
a result can always be traced back to the exact instruction text, and changing a prompt
is a reviewable diff rather than an invisible behaviour change.

Placeholders are ``{{NAME}}`` and substituted by plain replacement rather than
``str.format``, because these templates contain JSON braces and escaping them would make
the files harder to read and easier to break.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from clauseiq.config import REPO_ROOT

PROMPTS_DIR = REPO_ROOT / "prompts"

_HEADER = re.compile(r"^#\s*(?P<key>[a-z_]+)\s*:\s*(?P<value>.*)$")
_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    description: str
    template: str

    @property
    def id(self) -> str:
        """Stable identifier recorded in artifacts, e.g. ``extract@3``."""
        return f"{self.name}@{self.version}"

    def placeholders(self) -> set[str]:
        return set(_PLACEHOLDER.findall(self.template))

    def render(self, **values: str) -> str:
        """Substitute every placeholder. Unknown or missing placeholders are errors."""
        required = self.placeholders()
        supplied = {k.upper() for k in values}
        missing = required - supplied
        if missing:
            raise KeyError(f"prompt {self.id} missing placeholder(s): {sorted(missing)}")
        extra = supplied - required
        if extra:
            raise KeyError(f"prompt {self.id} given unknown placeholder(s): {sorted(extra)}")
        out = self.template
        for key, value in values.items():
            out = out.replace(f"{{{{{key.upper()}}}}}", str(value))
        return out


@lru_cache(maxsize=16)
def load_prompt(name: str) -> Prompt:
    """Load ``prompts/<name>.txt``, parsing its ``# key: value`` header."""
    path = PROMPTS_DIR / f"{name}.txt"
    if not path.exists():
        raise FileNotFoundError(f"prompt not found: {path}")

    meta: dict[str, str] = {}
    body_lines: list[str] = []
    in_header = True
    for line in path.read_text().splitlines():
        if in_header:
            m = _HEADER.match(line)
            if m:
                meta[m.group("key")] = m.group("value").strip()
                continue
            if not line.strip():
                continue
            in_header = False
        body_lines.append(line)

    if "version" not in meta:
        raise ValueError(f"prompt {path.name} has no '# version:' header")
    return Prompt(
        name=name,
        version=meta["version"],
        description=meta.get("description", ""),
        template="\n".join(body_lines).strip() + "\n",
    )
