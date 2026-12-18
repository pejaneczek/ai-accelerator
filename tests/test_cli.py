import pytest

from accelerator.cli import main
from conftest import EXAMPLES


@pytest.mark.parametrize("kind,name", [("agent", "my-agent"), ("mcp-server", "my-docs"), ("eval-suite", "my-agent-evals")])
def test_new_scaffolds_a_valid_asset(tmp_path, no_accel_env, kind, name, capsys):
    if kind == "eval-suite":  # the eval template targets ../my-agent/agent.yaml
        assert main(["new", "agent", str(tmp_path / "my-agent")]) == 0
    dest = tmp_path / name
    assert main(["new", kind, str(dest)]) == 0
    assert main(["validate", str(dest)]) == 0, capsys.readouterr().out


def test_new_refuses_non_empty_directory(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "f").write_text("")
    assert main(["new", "agent", str(tmp_path / "x")]) == 1


def test_validate_reports_errors(tmp_path, no_accel_env, capsys):
    (tmp_path / "agent.yaml").write_text("name: x\nmodle: y\n")
    assert main(["validate", str(tmp_path)]) == 1
    assert "unknown setting 'modle'" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["agent", "mcp-server", "eval-suite"])
def test_config_docs(kind, capsys):
    assert main(["config-docs", kind]) == 0
    assert "| Setting | Default | Description |" in capsys.readouterr().out


def test_examples_validate(no_accel_env):
    for d in ("support-agent", "docs-mcp", "support-agent-evals"):
        assert main(["validate", str(EXAMPLES / d)]) == 0


def test_mcp_docs(no_accel_env, capsys):
    assert main(["mcp", "docs", str(EXAMPLES / "docs-mcp" / "server.yaml")]) == 0
    assert "## `search_documents`" in capsys.readouterr().out
