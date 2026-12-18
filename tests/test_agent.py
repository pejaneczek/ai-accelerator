import pytest

from accelerator.agent import Agent
from accelerator.agent.loop import FALLBACK_BETA
from accelerator.config import ConfigError
from conftest import EXAMPLES, FakeClient, resp, text, tool_use

AGENT_YAML = EXAMPLES / "support-agent" / "agent.yaml"


def make(script, **kw):
    client = FakeClient(agent_script=script)
    return Agent.from_file(AGENT_YAML, client=client, **kw), client


def test_system_prompt_is_rendered_from_config_variables(no_accel_env):
    agent, _ = make([])
    assert "Northwind Outfitters" in agent.system_prompt
    assert "support@example.com" in agent.system_prompt
    assert "{{" not in agent.system_prompt


def test_tool_loop_runs_tools_and_returns_final_text(no_accel_env):
    agent, client = make([
        resp(tool_use("lookup_order", {"order_id": "NW-10001"}), stop_reason="tool_use"),
        resp(text("Your order NW-10001 was delivered.")),
    ])
    result = agent.run("where is NW-10001?")
    assert result.text == "Your order NW-10001 was delivered."
    assert result.stop_reason == "end_turn"
    assert result.turns == 2
    assert [c.name for c in result.tool_calls] == ["lookup_order"]
    assert '"status": "delivered"' in result.tool_calls[0].output
    second = client.beta.messages.calls[1]["messages"]
    assert second[-1]["content"][0]["tool_use_id"] == "tu_1"


def test_request_shape(no_accel_env):
    agent, client = make([resp(text("hi"))])
    agent.run("hello")
    kw = client.beta.messages.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"] == {"effort": "medium"}
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default"
    assert {t["name"] for t in kw["tools"]} == {"lookup_order", "create_refund_request"}
    assert all(t["strict"] for t in kw["tools"])


def test_model_override_drops_fallbacks_for_unsupported_model(no_accel_env):
    agent, client = make([resp(text("hi"))], model="claude-haiku-5-5")
    agent.run("hello")
    kw = client.beta.messages.calls[0]
    assert kw["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in kw and "betas" not in kw


def test_parallel_tool_results_go_back_in_one_message(no_accel_env):
    agent, client = make([
        resp(tool_use("lookup_order", {"order_id": "NW-10001"}, "a"),
             tool_use("lookup_order", {"order_id": "NW-10002"}, "b"), stop_reason="tool_use"),
        resp(text("done")),
    ])
    agent.run("both?")
    results = client.beta.messages.calls[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["a", "b"]


def test_tool_errors_and_bad_input_are_returned_to_the_model(no_accel_env):
    agent, client = make([
        resp(tool_use("lookup_order", {"order_id": "NW-0"}, "a"),
             tool_use("lookup_order", {"wrong": 1}, "b"),
             tool_use("no_such_tool", {}, "c"), stop_reason="tool_use"),
        resp(text("sorry")),
    ])
    result = agent.run("x")
    assert all(c.is_error for c in result.tool_calls)
    results = client.beta.messages.calls[1]["messages"][-1]["content"]
    assert all(r["is_error"] for r in results)
    assert "no order with ID" in results[0]["content"]
    assert "invalid input" in results[1]["content"]
    assert "not available in this deployment" in results[2]["content"]


def test_max_turns_cap(no_accel_env, monkeypatch):
    monkeypatch.setenv("ACCEL_AGENT__MAX_TURNS", "2")
    loop = [resp(tool_use("lookup_order", {"order_id": "NW-10001"}), stop_reason="tool_use") for _ in range(3)]
    agent, _ = make(loop)
    result = agent.run("x")
    assert result.stop_reason == "max_turns" and result.turns == 2


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_terminal_stop_reasons(no_accel_env, reason):
    agent, _ = make([resp(text("partial"), stop_reason=reason)])
    assert agent.run("x").stop_reason == reason


def test_pause_turn_continues(no_accel_env):
    agent, client = make([resp(text("..."), stop_reason="pause_turn"), resp(text("done"))])
    assert agent.run("x").text == "done"
    assert len(client.beta.messages.calls) == 2


def test_missing_placeholder_value_is_a_config_error(tmp_path):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "system.md").write_text("Hello {{team}}")
    (tmp_path / "agent.yaml").write_text("name: x\n")
    with pytest.raises(ConfigError, match="team"):
        Agent.from_file(tmp_path / "agent.yaml", client=FakeClient())
