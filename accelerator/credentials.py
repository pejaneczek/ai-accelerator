"""Credentials by reference.

Config files never hold secrets. They hold references that are resolved at
load time:

    ${env:NAME}             value of environment variable NAME (error if unset)
    ${env:NAME:-fallback}   value of NAME, or 'fallback' if unset (for demos/dev)
    ${file:path}            contents of a file (stripped), e.g. a mounted secret;
                            relative paths resolve against the config file

References work in any string setting. Under a ``credentials`` mapping, and for
any setting named ``auth_token``, they are mandatory (literal values are
rejected) and every resolved value is registered for redaction, so it never
reaches an audit log or a generated doc.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any, Mapping

REF = re.compile(r"\$\{(env|file):([^}]+?)(?::-([^}]*))?\}")
REDACTED = "[REDACTED]"
SECRET_KEYS = {"credentials", "auth_token"}  # values under these keys must be references

_secrets: set[str] = set()
_lock = threading.Lock()


class CredentialError(ValueError):
    pass


def register_secret(value: str) -> None:
    if value and len(value) >= 4:
        with _lock:
            _secrets.add(value)


def redact(obj: Any) -> Any:
    """Replace every registered secret value inside strings, lists and dicts."""
    if isinstance(obj, str):
        with _lock:
            secrets = sorted(_secrets, key=len, reverse=True)
        for s in secrets:
            if s in obj:
                obj = obj.replace(s, REDACTED)
        return obj
    if isinstance(obj, Mapping):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact(v) for v in obj]
    return obj


def _resolve_one(kind: str, name: str, fallback: str | None, env: Mapping[str, str], base_dir: Path) -> str:
    if kind == "env":
        if name in env:
            return env[name]
        if fallback is not None:
            return fallback
        raise CredentialError(f"environment variable {name} is not set (referenced as ${{env:{name}}})")
    path = Path(name).expanduser()
    path = path if path.is_absolute() else base_dir / path
    if not path.is_file():
        raise CredentialError(f"credential file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def resolve_string(value: str, env: Mapping[str, str], base_dir: Path) -> str:
    return REF.sub(lambda m: _resolve_one(m.group(1), m.group(2), m.group(3), env, base_dir), value)


def resolve_refs(obj: Any, env: Mapping[str, str] | None = None, base_dir: str | Path = ".",
                 _in_credentials: bool = False, _path: str = "") -> Any:
    """Return a copy of ``obj`` with every reference resolved."""
    env = os.environ if env is None else env
    base = Path(base_dir)
    if isinstance(obj, str):
        if _in_credentials:
            if not REF.fullmatch(obj.strip()):
                raise CredentialError(
                    f"'{_path}' must be a reference such as ${{env:NAME}} or ${{file:/run/secrets/name}}, "
                    "not a literal value: credentials are never stored in config"
                )
            value = resolve_string(obj.strip(), env, base)
            register_secret(value)
            return value
        return resolve_string(obj, env, base)
    if isinstance(obj, Mapping):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and k.startswith("_"):
                out[k] = v
                continue
            p = f"{_path}.{k}" if _path else str(k)
            out[k] = resolve_refs(v, env, base, _in_credentials or k in SECRET_KEYS, p)
        return out
    if isinstance(obj, list):
        return [resolve_refs(v, env, base, _in_credentials, f"{_path}[{i}]") for i, v in enumerate(obj)]
    return obj
