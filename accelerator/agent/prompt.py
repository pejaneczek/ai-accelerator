"""System prompt rendering: templates hold the wording, config holds the domain values."""

from __future__ import annotations

import re
from typing import Mapping

from accelerator.config import ConfigError

PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def placeholders(template: str) -> set[str]:
    return set(PLACEHOLDER.findall(template))


def render(template: str, variables: Mapping[str, object], source: str = "<template>") -> str:
    missing = placeholders(template) - set(variables)
    if missing:
        raise ConfigError(
            f"{source}: placeholders {sorted(missing)} have no value. "
            "Set them under system_prompt.variables in the agent config."
        )
    return PLACEHOLDER.sub(lambda m: str(variables[m.group(1)]), template)
