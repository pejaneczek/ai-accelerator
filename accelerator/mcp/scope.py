"""Scope enforcement. Every filesystem access by a tool goes through ``Scope``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterator, Mapping

from mcp.server.mcpserver.exceptions import ToolError

from accelerator.config import ConfigError, resolve_path


class ScopeError(ToolError, PermissionError):
    """A deliberate refusal. Its message is returned to the client as an is_error tool result."""


@dataclass
class Scope:
    roots: dict[str, Path]
    allow_write: bool
    max_file_bytes: int
    allowed_extensions: tuple[str, ...]
    max_results: int

    @classmethod
    def from_config(cls, cfg: Mapping[str, Any]) -> "Scope":
        s = cfg["scope"]
        roots: dict[str, Path] = {}
        for name, directory in s["roots"].items():
            if "/" in name or name in ("", ".", ".."):
                raise ConfigError(f"scope.roots: invalid root name '{name}'")
            path = resolve_path(cfg, directory)
            if not path.is_dir():
                raise ConfigError(f"scope.roots.{name}: directory does not exist: {path}")
            roots[name] = path.resolve()
        if not roots:
            raise ConfigError("scope.roots must name at least one directory")
        return cls(
            roots=roots,
            allow_write=s["allow_write"],
            max_file_bytes=s["max_file_bytes"],
            allowed_extensions=tuple(e.lower() for e in s["allowed_extensions"]),
            max_results=s["max_results"],
        )

    # -- path handling ----------------------------------------------------
    def resolve(self, ref: str) -> Path:
        """Map '<root>/<rel>' to an absolute path inside that root, or raise."""
        pure = PurePosixPath(ref.strip())
        if pure.is_absolute() or not pure.parts:
            raise ScopeError(f"path must be '<root>/<relative path>', got '{ref}'. Roots: {sorted(self.roots)}")
        root_name, *rest = pure.parts
        if root_name not in self.roots:
            raise ScopeError(f"unknown root '{root_name}'. Roots: {sorted(self.roots)}")
        if ".." in rest:
            raise ScopeError("'..' is not allowed in paths")
        root = self.roots[root_name]
        target = (root.joinpath(*rest)).resolve()
        if target != root and root not in target.parents:  # catches symlink escapes
            raise ScopeError(f"'{ref}' resolves outside root '{root_name}'")
        return target

    def ref_for(self, path: Path) -> str:
        for name, root in self.roots.items():
            if path == root or root in path.parents:
                rel = path.relative_to(root).as_posix()
                return name if rel == "." else f"{name}/{rel}"
        raise ScopeError(f"{path} is outside every root")

    def check_file(self, path: Path) -> None:
        if path.suffix.lower() not in self.allowed_extensions:
            raise ScopeError(f"extension '{path.suffix}' is not allowed. Allowed: {list(self.allowed_extensions)}")

    def iter_files(self, start: Path, pattern: str = "*") -> Iterator[Path]:
        for p in sorted(start.rglob(pattern)):
            if p.is_file() and p.suffix.lower() in self.allowed_extensions:
                resolved = p.resolve()
                if any(resolved == r or r in resolved.parents for r in self.roots.values()):
                    yield resolved
