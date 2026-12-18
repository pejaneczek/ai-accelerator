"""MCP Server Package: document tools whose reach is set entirely by config.

Every tool input is declared with a description, so the generated tool schema
is the documentation (`accelerator mcp docs` renders it to TOOLS.md). Every
tool call is written to the audit log with the paths it touched.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Callable, Mapping

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from accelerator.audit import AuditLog
from accelerator.config import ConfigError, load_config
from accelerator.mcp.scope import Scope, ScopeError
from accelerator.mcp.spec import MCP_SPEC

READ_TOOLS = ("list_documents", "read_document", "search_documents")
WRITE_TOOLS = ("write_document",)
BUILTIN_TOOLS = READ_TOOLS + WRITE_TOOLS

# Listed in every server's asset card. Keep in step with the code below and scope.py.
HANDLED_FAILURES = [
    "Path outside the configured roots ('..', absolute paths, unknown root, symlink escape): refused with an is_error result naming the roots.",
    "File extension not in scope.allowed_extensions: refused; such files are also hidden from list and search.",
    "File larger than scope.max_file_bytes: read or write refused with the size and the limit.",
    "Document does not exist: refused with 'no document at <path>'.",
    "write_document while scope.allow_write is false: the tool is not exposed at all.",
    "Too many matches: list and search stop at scope.max_results.",
    "Unexpected exception inside a tool: the client gets a generic error (details stay in the server log); the audit log records it as 'error'.",
]

PathArg = Annotated[str, Field(description="Document path written '<root>/<relative path>', e.g. 'docs/guide.md'. Call list_documents to see valid paths.")]


@dataclass
class PluginContext:
    """What a plugin's register(ctx) receives."""

    scope: Scope
    credentials: dict[str, str]
    audit: AuditLog
    config: Mapping[str, Any]
    _tools: dict[str, Callable[..., Any]] = field(default_factory=dict)

    def tool(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        """Decorator: offer a tool. Document every input with Annotated[..., Field(description=...)]."""
        if fn.__name__ in BUILTIN_TOOLS or fn.__name__ in self._tools:
            raise ConfigError(f"plugin tool name '{fn.__name__}' is already taken")
        self._tools[fn.__name__] = fn
        return fn

    def credential(self, name: str) -> str:
        if name not in self.credentials:
            raise ConfigError(f"credentials has no entry '{name}' (configured: {sorted(self.credentials)})")
        return self.credentials[name]


def _builtin_tools(scope: Scope, audit: AuditLog) -> dict[str, Callable[..., Any]]:
    def list_documents(
        directory: Annotated[str, Field(description="Root name or '<root>/<subdirectory>' to list. Empty string lists every root.")] = "",
        pattern: Annotated[str, Field(description="Glob matched against file names, e.g. '*.md'.")] = "*",
    ) -> list[str]:
        """List documents the server can read, as '<root>/<path>' strings (capped at scope.max_results)."""
        with audit.action("mcp.list_documents", {"directory": directory, "pattern": pattern}) as act:
            starts = list(scope.roots.values()) if not directory.strip() else [scope.resolve(directory)]
            out: list[str] = []
            for start in starts:
                if not start.is_dir():
                    raise ScopeError(f"'{directory}' is not a directory")
                act.touch(scope.ref_for(start) + "/")
                for p in scope.iter_files(start, pattern):
                    out.append(scope.ref_for(p))
                    if len(out) >= scope.max_results:
                        break
                if len(out) >= scope.max_results:
                    break
            act.detail["returned"] = len(out)
            return out

    def read_document(path: PathArg) -> str:
        """Return the full text of one document."""
        with audit.action("mcp.read_document", {"path": path}) as act:
            target = scope.resolve(path)
            scope.check_file(target)
            if not target.is_file():
                raise ScopeError(f"no document at '{path}'")
            size = target.stat().st_size
            if size > scope.max_file_bytes:
                raise ScopeError(f"'{path}' is {size} bytes; the limit is {scope.max_file_bytes}")
            act.touch(scope.ref_for(target))
            act.detail["bytes"] = size
            return target.read_text(encoding="utf-8", errors="replace")

    def search_documents(
        query: Annotated[str, Field(description="Case-insensitive text to find. Matched literally, not as a regex.", min_length=1)],
        directory: Annotated[str, Field(description="Limit the search to a root or '<root>/<subdirectory>'. Empty searches every root.")] = "",
    ) -> list[dict[str, Any]]:
        """Find lines containing the query. Returns [{path, line, text}] (capped at scope.max_results)."""
        with audit.action("mcp.search_documents", {"query": query, "directory": directory}) as act:
            needle = query.lower()
            starts = list(scope.roots.values()) if not directory.strip() else [scope.resolve(directory)]
            hits: list[dict[str, Any]] = []
            for start in starts:
                for p in scope.iter_files(start):
                    if p.stat().st_size > scope.max_file_bytes:
                        continue
                    act.touch(scope.ref_for(p))  # every file scanned counts as read
                    for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        if needle in line.lower():
                            hits.append({"path": scope.ref_for(p), "line": n, "text": line.strip()[:300]})
                            if len(hits) >= scope.max_results:
                                act.detail["hits"] = len(hits)
                                return hits
            act.detail["hits"] = len(hits)
            return hits

    def write_document(
        path: PathArg,
        content: Annotated[str, Field(description="Full new text of the document. Replaces any existing content.")],
    ) -> str:
        """Create or overwrite a document. Only exposed when scope.allow_write is true."""
        with audit.action("mcp.write_document", {"path": path, "bytes": len(content.encode("utf-8"))}) as act:
            if not scope.allow_write:
                raise ScopeError("writing is disabled (scope.allow_write is false)")
            target = scope.resolve(path)
            scope.check_file(target)
            data = content.encode("utf-8")
            if len(data) > scope.max_file_bytes:
                raise ScopeError(f"content is {len(data)} bytes; the limit is {scope.max_file_bytes}")
            act.detail["created"] = not target.exists()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            act.touch(scope.ref_for(target))
            return f"wrote {len(data)} bytes to {scope.ref_for(target)}"

    return {f.__name__: f for f in (list_documents, read_document, search_documents, write_document)}


def build_server(cfg: Mapping[str, Any], audit: AuditLog | None = None) -> MCPServer:
    from accelerator.agent.tools import load_handler

    scope = Scope.from_config(cfg)
    audit = audit or AuditLog.from_config(cfg, asset="mcp-server")
    builtins = _builtin_tools(scope, audit)
    if not scope.allow_write:
        for name in WRITE_TOOLS:
            builtins.pop(name)

    ctx = PluginContext(scope=scope, credentials=dict(cfg["credentials"]), audit=audit, config=cfg)
    for ref in cfg["tools"]["plugins"]:
        register = load_handler(ref, cfg.get("_base_dir", "."))
        register(ctx)
    available = {**builtins, **ctx._tools}

    enabled = cfg["tools"]["enabled"]
    if enabled is not None:
        if not scope.allow_write and set(enabled) & set(WRITE_TOOLS):
            raise ConfigError("tools.enabled lists write_document but scope.allow_write is false")
        unknown = set(enabled) - set(available)
        if unknown:
            raise ConfigError(f"tools.enabled: unknown tools {sorted(unknown)}. Available: {sorted(available)}")
        available = {n: f for n, f in available.items() if n in enabled}

    server = MCPServer(name=cfg["name"], instructions=cfg["instructions"])
    for fn in available.values():
        server.tool()(fn)
    return server


def load_server(path: str | Path) -> MCPServer:
    return build_server(load_config(MCP_SPEC, path))


def tool_docs_markdown(server: MCPServer) -> str:
    """Render the live tool schemas as Markdown, so docs cannot drift from code."""
    tools = asyncio.run(server.list_tools())
    lines = [f"# Tools exposed by `{server.name}`", ""]
    for t in tools:
        lines += [f"## `{t.name}`", "", (t.description or "").strip(), "", "| Input | Type | Required | Default | Description |", "|---|---|---|---|---|"]
        schema = t.input_schema or {}
        required = set(schema.get("required", []))
        for name, prop in schema.get("properties", {}).items():
            default = f"`{prop['default']!r}`" if "default" in prop else ""
            lines.append(f"| `{name}` | {prop.get('type', 'any')} | {'yes' if name in required else 'no'} | {default} | {prop.get('description', '')} |")
        lines.append("")
    return "\n".join(lines)


def undocumented_inputs(server: MCPServer) -> list[str]:
    """Return 'tool.input' for every input that lacks a description."""
    missing = []
    for t in asyncio.run(server.list_tools()):
        for name, prop in (t.input_schema or {}).get("properties", {}).items():
            if not prop.get("description"):
                missing.append(f"{t.name}.{name}")
    return missing
