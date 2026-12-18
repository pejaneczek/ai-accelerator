import pytest

from accelerator.agent.spec import AGENT_SPEC
from accelerator.config import ConfigError
from accelerator.mcp.spec import MCP_SPEC


def test_defaults_fill_unset_values():
    cfg = AGENT_SPEC.resolve({"name": "a"}, env={})
    assert cfg["model"] == "claude-opus-5-5"
    assert cfg["max_turns"] == 20
    assert cfg["system_prompt"]["template"] == "prompts/system.md"
    assert cfg["system_prompt"]["variables"] == {}


def test_file_values_override_defaults_and_nested_merge_keeps_siblings():
    cfg = AGENT_SPEC.resolve({"name": "a", "system_prompt": {"variables": {"x": 1}}}, env={})
    assert cfg["system_prompt"] == {"template": "prompts/system.md", "variables": {"x": 1}}


def test_env_overrides_file_and_parses_json():
    env = {"ACCEL_AGENT__MODEL": "claude-sonnet-5-5", "ACCEL_AGENT__MAX_TURNS": "5"}
    cfg = AGENT_SPEC.resolve({"name": "a", "model": "claude-opus-5-5"}, env=env)
    assert cfg["model"] == "claude-sonnet-5-5"
    assert cfg["max_turns"] == 5


def test_env_nested_mapping():
    cfg = MCP_SPEC.resolve({"scope": {"roots": {"a": "."}}}, env={"ACCEL_MCP__SCOPE__ROOTS": '{"b": "/srv"}'})
    assert cfg["scope"]["roots"] == {"b": "/srv"}


def test_unknown_setting_is_rejected_with_hint():
    with pytest.raises(ConfigError, match="unknown setting 'modle'.*config-docs agent"):
        AGENT_SPEC.resolve({"name": "a", "modle": "x"}, env={})


def test_unknown_env_var_is_rejected():
    with pytest.raises(ConfigError, match="ACCEL_AGENT__NOPE"):
        AGENT_SPEC.resolve({"name": "a"}, env={"ACCEL_AGENT__NOPE": "1"})


def test_required_and_type_and_choices():
    with pytest.raises(ConfigError, match="'name' is required"):
        AGENT_SPEC.resolve({}, env={})
    with pytest.raises(ConfigError, match="max_turns' must be int"):
        AGENT_SPEC.resolve({"name": "a", "max_turns": "many"}, env={})
    with pytest.raises(ConfigError, match="effort' must be one of"):
        AGENT_SPEC.resolve({"name": "a", "effort": "extreme"}, env={})


def test_every_setting_is_documented():
    for spec in (AGENT_SPEC, MCP_SPEC):
        md = spec.describe_markdown()
        for s in spec.settings:
            assert s.doc.strip(), s.key
            assert f"`{s.key}`" in md
