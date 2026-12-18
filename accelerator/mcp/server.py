"""MCP Server Package: document tools whose reach is set entirely by config.

Every tool input is declared with a description, so the generated tool schema
is the documentation (`accelerator mcp docs` renders it to TOOLS.md).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated, Any, Mapping

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from accelerator.config import ConfigError, load_config
from accelerator.mcp.scope import Scope, ScopeError
from accelerator.mcp.spec import MCP_SPEC

READ_TOOLS = ("list_documents", "read_document", "search_documents")
WRITE_TOOLS = ("write_document",)
ALL_TOOLS = READ_TOOLS + WRITE_TOOLS

PathArg = Annotated[str, Field(description="Document path written '<root>/<relative path>', e.g. 'docs/guide.md'. Call list_documents to see valid paths.")]


def build_server(cfg: Mapping[str, Any]) -> MCPServer:
    scope = Scope.from_config(cfg)
    enabled = cfg["tools"]["enabled"]
    if enabled is not None:
        unknown = set(enabled) - set(ALL_TOOLS)
        if unknown:
            raise ConfigError(f"tools.enabled: unknown tools {sorted(unknown)}. Available: {list(ALL_TOOLS)}")
        if not scope.allow_write and set(enabled) & set(WRITE_TOOLS):
            raise ConfigError("tools.enabled lists write_document but scope.allow_write is false")
    wanted = set(enabled) if enabled is not None else set(READ_TOOLS) | (set(WRITE_TOOLS) if scope.allow_write else set())

    server = MCPServer(name=cfg["name"], instructions=cfg["instructions"])

    def list_documents(
        directory: Annotated[str, Field(description="Root name or '<root>/<subdirectory>' to list. Empty string lists every root.")] = "",
        pattern: Annotated[str, Field(description="Glob matched against file names, e.g. '*.md'.")] = "*",
    ) -> list[str]:
        """List documents the server can read, as '<root>/<path>' strings (capped at scope.max_results)."""
        starts = list(scope.roots.values()) if not directory.strip() else [scope.resolve(directory)]
        out: list[str] = []
        for start in starts:
            if not start.is_dir():
                raise ScopeError(f"'{directory}' is not a directory")
            for p in scope.iter_files(start, pattern):
                out.append(scope.ref_for(p))
                if len(out) >= scope.max_results:
                    return out
        return out

    def read_document(path: PathArg) -> str:
        """Return the full text of one document."""
        target = scope.resolve(path)
        scope.check_file(target)
        if not target.is_file():
            raise ScopeError(f"no document at '{path}'")
        size = target.stat().st_size
        if size > scope.max_file_bytes:
            raise ScopeError(f"'{path}' is {size} bytes; the limit is {scope.max_file_bytes}")
        return target.read_text(encoding="utf-8", errors="replace")

    def search_documents(
        query: Annotated[str, Field(description="Case-insensitive text to find. Matched literally, not as a regex.", min_length=1)],
        directory: Annotated[str, Field(description="Limit the search to a root or '<root>/<subdirectory>'. Empty searches every root.")] = "",
    ) -> list[dict[str, Any]]:
        """Find lines containing the query. Returns [{path, line, text}] (capped at scope.max_results)."""
        needle = query.lower()
        starts = list(scope.roots.values()) if not directory.strip() else [scope.resolve(directory)]
        hits: list[dict[str, Any]] = []
        for start in starts:
            for p in scope.iter_files(start):
                if p.stat().st_size > scope.max_file_bytes:
                    continue
                for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if needle in line.lower():
                        hits.append({"path": scope.ref_for(p), "line": n, "text": line.strip()[:300]})
                        if len(hits) >= scope.max_results:
                            return hits
        return hits

    def write_document(
        path: PathArg,
        content: Annotated[str, Field(description="Full new text of the document. Replaces any existing content.")],
    ) -> str:
        """Create or overwrite a document. Only exposed when scope.allow_write is true."""
        if not scope.allow_write:
            raise ScopeError("writing is disabled (scope.allow_write is false)")
        target = scope.resolve(path)
        scope.check_file(target)
        data = content.encode("utf-8")
        if len(data) > scope.max_file_bytes:
            raise ScopeError(f"content is {len(data)} bytes; the limit is {scope.max_file_bytes}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return f"wrote {len(data)} bytes to {scope.ref_for(target)}"

    for fn in (list_documents, read_document, search_documents, write_document):
        if fn.__name__ in wanted:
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
