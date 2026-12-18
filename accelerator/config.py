"""Shared configuration layer for every asset type.

Each asset declares a ``ConfigSpec``: the full list of settings it accepts,
each with a default and a one-line doc. A team installing the asset writes a
YAML file that sets only the values it wants to change; everything else falls
back to the documented default. Environment variables can override any
setting at deploy time without touching the file.

Resolution order (later wins):
    1. defaults declared in the spec
    2. the YAML file
    3. environment variables  ``<PREFIX>__<SECTION>__<KEY>=<value>``
       (values are parsed as JSON when possible, otherwise kept as strings)
"""

from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml


class ConfigError(ValueError):
    """Raised when a config file is invalid. The message says how to fix it."""


_MISSING = object()


@dataclass(frozen=True)
class Setting:
    key: str  # dotted path, e.g. "scope.roots"
    default: Any
    doc: str
    types: tuple[type, ...] = (object,)
    required: bool = False
    choices: tuple[Any, ...] | None = None


@dataclass
class ConfigSpec:
    asset: str
    env_prefix: str
    settings: list[Setting] = field(default_factory=list)
    env_example: str = ""  # e.g. 'MODEL=claude-sonnet-5-5', shown in the generated docs

    # -- lookup -----------------------------------------------------------
    def by_key(self) -> dict[str, Setting]:
        return {s.key: s for s in self.settings}

    def _leaf_prefixes(self) -> set[str]:
        return {s.key for s in self.settings}

    def _section_prefixes(self) -> set[str]:
        out: set[str] = set()
        for s in self.settings:
            parts = s.key.split(".")
            for i in range(1, len(parts)):
                out.add(".".join(parts[:i]))
        return out

    # -- resolution -------------------------------------------------------
    def defaults(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for s in self.settings:
            _set_path(out, s.key, copy.deepcopy(s.default))
        return out

    def resolve(
        self,
        raw: Mapping[str, Any] | None,
        env: Mapping[str, str] | None = None,
        source: str = "<config>",
    ) -> dict[str, Any]:
        raw = dict(raw or {})
        self._check_unknown(raw, "", source)
        merged = _deep_merge(self.defaults(), raw, leaves=self._leaf_prefixes())
        for key, value in self._env_overrides(os.environ if env is None else env).items():
            _set_path(merged, key, value)
        self._check_values(merged, source)
        return merged

    def _check_unknown(self, raw: Mapping[str, Any], prefix: str, source: str) -> None:
        leaves, sections = self._leaf_prefixes(), self._section_prefixes()
        for k, v in raw.items():
            path = f"{prefix}{k}"
            if path in leaves:
                continue
            if path in sections and isinstance(v, Mapping):
                self._check_unknown(v, path + ".", source)
                continue
            known = ", ".join(sorted(leaves))
            raise ConfigError(
                f"{source}: unknown setting '{path}'. Known settings: {known}. "
                f"Run `accelerator config-docs {self.asset}` for descriptions."
            )

    def _env_overrides(self, env: Mapping[str, str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        leaves = self.by_key()
        pfx = self.env_prefix + "__"
        for name, value in env.items():
            if not name.startswith(pfx):
                continue
            key = ".".join(p.lower() for p in name[len(pfx):].split("__"))
            if key not in leaves:
                raise ConfigError(f"environment variable {name} does not map to a known setting ('{key}')")
            try:
                out[key] = json.loads(value)
            except json.JSONDecodeError:
                out[key] = value
        return out

    def _check_values(self, cfg: Mapping[str, Any], source: str) -> None:
        for s in self.settings:
            value = _get_path(cfg, s.key)
            if value is None:
                if s.required:
                    raise ConfigError(f"{source}: '{s.key}' is required. {s.doc}")
                continue
            if s.types != (object,) and not isinstance(value, s.types):
                names = " or ".join(t.__name__ for t in s.types)
                raise ConfigError(f"{source}: '{s.key}' must be {names}, got {type(value).__name__}")
            if s.choices is not None and value not in s.choices:
                raise ConfigError(f"{source}: '{s.key}' must be one of {list(s.choices)}, got {value!r}")

    # -- documentation ----------------------------------------------------
    def describe_markdown(self) -> str:
        lines = [
            f"# `{self.asset}` configuration",
            "",
            f"Override any setting with an environment variable: `{self.env_prefix}__<SECTION>__<KEY>`"
            + (f" (e.g. `{self.env_prefix}__{self.env_example}`)" if self.env_example else "") + ". "
            "Values are parsed as JSON when possible.",
            "",
            "| Setting | Default | Description |",
            "|---|---|---|",
        ]
        for s in self.settings:
            default = "**required**" if s.required else f"`{json.dumps(s.default)}`"
            doc = s.doc + (f" One of: {', '.join(map(str, s.choices))}." if s.choices else "")
            lines.append(f"| `{s.key}` | {default} | {doc} |")
        return "\n".join(lines) + "\n"


# -- helpers ----------------------------------------------------------------

def load_yaml(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: invalid YAML: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    return data


def load_config(spec: ConfigSpec, path: str | Path, env: Mapping[str, str] | None = None,
                resolve_refs: bool = True) -> dict[str, Any]:
    """Load a YAML file and resolve it against ``spec``. Adds ``_base_dir``.

    With ``resolve_refs`` (the default) credential references such as
    ``${env:NAME}`` are replaced by their values. Pass False to keep the
    references, e.g. when generating documentation.
    """
    from accelerator.credentials import CredentialError, resolve_refs as _resolve

    path = Path(path).resolve()
    cfg = spec.resolve(load_yaml(path), env=env, source=str(path))
    if resolve_refs:
        try:
            cfg = _resolve(cfg, env=env, base_dir=path.parent)
        except CredentialError as e:
            raise ConfigError(f"{path}: {e}") from e
    cfg["_base_dir"] = str(path.parent)
    cfg["_path"] = str(path)
    return cfg


def resolve_path(cfg: Mapping[str, Any], value: str | Path) -> Path:
    p = Path(value).expanduser()
    return p if p.is_absolute() else (Path(cfg.get("_base_dir", ".")) / p).resolve()


def _get_path(d: Mapping[str, Any], key: str, default: Any = None) -> Any:
    cur: Any = d
    for part in key.split("."):
        if not isinstance(cur, Mapping) or part not in cur:
            return default
        cur = cur[part]
    return cur


def _set_path(d: dict[str, Any], key: str, value: Any) -> None:
    parts = key.split(".")
    cur = d
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def _deep_merge(base: dict[str, Any], over: Mapping[str, Any], leaves: Iterable[str], prefix: str = "") -> dict[str, Any]:
    leaves = set(leaves)
    for k, v in over.items():
        path = f"{prefix}{k}"
        if path not in leaves and isinstance(v, Mapping) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v, leaves, path + ".")
        else:
            base[k] = copy.deepcopy(v)
    return base


get_path = _get_path
