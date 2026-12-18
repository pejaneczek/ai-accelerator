import asyncio
import os

import pytest
from types import SimpleNamespace

from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from accelerator.config import ConfigError
from accelerator.mcp.server import build_server, tool_docs_markdown, undocumented_inputs
from accelerator.mcp.spec import MCP_SPEC


def cfg(tmp_path, **scope):
    raw = {"scope": {"roots": {"docs": str(tmp_path / "docs")}, **scope}}
    c = MCP_SPEC.resolve(raw, env={})
    c["_base_dir"] = str(tmp_path)
    return c


@pytest.fixture
def docs(tmp_path):
    d = tmp_path / "docs"
    (d / "sub").mkdir(parents=True)
    (d / "a.md").write_text("Alpha refund policy\nsecond line")
    (d / "sub" / "b.md").write_text("Beta")
    (d / "secret.env").write_text("TOKEN=x")
    (tmp_path / "outside.md").write_text("outside")
    return tmp_path


def call(server, name, args):
    """Call a tool the way a client sees it: refusals come back as is_error results with their message."""
    try:
        return asyncio.run(server.call_tool(name, args))
    except ToolError as e:
        return SimpleNamespace(is_error=True, content=[SimpleNamespace(text=str(e))])


def tool_names(server):
    return {t.name for t in asyncio.run(server.list_tools())}


def test_read_only_by_default(docs):
    server = build_server(cfg(docs))
    assert tool_names(server) == {"list_documents", "read_document", "search_documents"}


def test_write_tool_only_when_scope_allows(docs):
    server = build_server(cfg(docs, allow_write=True))
    assert "write_document" in tool_names(server)
    res = call(server, "write_document", {"path": "docs/new/c.md", "content": "hi"})
    assert not res.is_error
    assert (docs / "docs" / "new" / "c.md").read_text() == "hi"


def test_list_and_read_respect_extensions(docs):
    server = build_server(cfg(docs))
    listed = call(server, "list_documents", {}).structured_content["result"]
    assert listed == ["docs/a.md", "docs/sub/b.md"]
    assert call(server, "read_document", {"path": "docs/a.md"}).content[0].text.startswith("Alpha")
    assert call(server, "read_document", {"path": "docs/secret.env"}).is_error


@pytest.mark.parametrize("path", ["docs/../outside.md", "/etc/passwd", "other/a.md", "docs/sub/../../outside.md"])
def test_paths_outside_scope_are_refused(docs, path):
    server = build_server(cfg(docs))
    assert call(server, "read_document", {"path": path}).is_error


def test_symlink_escape_is_refused(docs):
    os.symlink(docs / "outside.md", docs / "docs" / "link.md")
    server = build_server(cfg(docs))
    assert call(server, "read_document", {"path": "docs/link.md"}).is_error
    assert "docs/link.md" not in call(server, "list_documents", {}).structured_content["result"]


def test_search_and_max_results(docs):
    server = build_server(cfg(docs, max_results=1))
    hits = call(server, "search_documents", {"query": "REFUND"}).structured_content["result"]
    assert hits == [{"path": "docs/a.md", "line": 1, "text": "Alpha refund policy"}]
    assert len(call(server, "list_documents", {}).structured_content["result"]) == 1


def test_refusals_carry_their_reason_and_are_not_crashes(docs):
    server = build_server(cfg(docs))
    with pytest.raises(ToolError) as exc:
        asyncio.run(server.call_tool("read_document", {"path": "docs/../outside.md"}))
    assert not isinstance(exc.value, UnexpectedToolError)
    assert "'..' is not allowed" in str(exc.value)


def test_max_file_bytes(docs):
    server = build_server(cfg(docs, max_file_bytes=5))
    assert call(server, "read_document", {"path": "docs/a.md"}).is_error


def test_tools_enabled_subset_and_validation(docs):
    c = cfg(docs)
    c["tools"]["enabled"] = ["read_document"]
    assert tool_names(build_server(c)) == {"read_document"}
    c["tools"]["enabled"] = ["write_document"]
    with pytest.raises(ConfigError, match="allow_write"):
        build_server(c)


def test_missing_root_directory_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        build_server(cfg(tmp_path))


def test_every_tool_input_is_documented(docs):
    server = build_server(cfg(docs, allow_write=True))
    assert undocumented_inputs(server) == []
    md = tool_docs_markdown(server)
    for name in ("list_documents", "read_document", "search_documents", "write_document"):
        assert f"## `{name}`" in md
