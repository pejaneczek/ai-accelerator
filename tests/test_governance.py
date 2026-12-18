"""Parameterize / document / audit requirements: credentials by reference, scope, audit trail, asset cards."""

import json
import shutil

import pytest

from accelerator.agent import Agent
from accelerator.audit import AuditLog, read_log
from accelerator.card import agent_card, eval_card, mcp_card
from accelerator.config import ConfigError
from accelerator.credentials import REDACTED, register_secret, resolve_refs
from accelerator.evals import evaluate_gate, load_suite, run_suite
from accelerator.mcp.server import load_server
from conftest import EXAMPLES, FakeClient, judge_response, resp, text, tool_use

AGENT_YAML = EXAMPLES / "support-agent" / "agent.yaml"


# -- credentials by reference -------------------------------------------------

def test_refs_resolve_from_env_file_and_fallback(tmp_path):
    (tmp_path / "tok").write_text("from-file\n")
    cfg = {"a": "${env:X}", "b": "${env:MISSING:-dflt}", "c": "${file:tok}", "d": "pre-${env:X}-post"}
    out = resolve_refs(cfg, env={"X": "ex"}, base_dir=tmp_path)
    assert out == {"a": "ex", "b": "dflt", "c": "from-file", "d": "pre-ex-post"}


def test_missing_env_ref_is_an_error():
    with pytest.raises(ValueError, match="NOPE is not set"):
        resolve_refs({"a": "${env:NOPE}"}, env={})


def test_literal_credentials_are_rejected(tmp_path):
    shutil.copytree(EXAMPLES / "support-agent", tmp_path / "a")
    cfg = tmp_path / "a" / "agent.yaml"
    cfg.write_text(cfg.read_text().replace("${env:NW_REFUND_API_TOKEN:-demo-refund-token}", "sk-literal-secret"))
    with pytest.raises(ConfigError, match="must be a reference"):
        Agent.from_file(cfg, client=FakeClient())


def test_credential_reaches_handler_and_is_redacted_from_audit(monkeypatch, audit_file):
    monkeypatch.setenv("NW_REFUND_API_TOKEN", "super-secret-token-123")
    agent = Agent.from_file(AGENT_YAML, client=FakeClient(agent_script=[
        resp(tool_use("create_refund_request", {"order_id": "NW-10001", "reason": "super-secret-token-123 fit"}),
             stop_reason="tool_use"),
        resp(text("Opened RF-501.")),
    ]))
    assert agent.config["credentials"]["refund_api_token"] == "super-secret-token-123"
    result = agent.run("refund please")
    assert not result.tool_calls[0].is_error
    log = audit_file.read_text()
    assert "super-secret-token-123" not in log and REDACTED in log


def test_card_shows_reference_never_value(monkeypatch):
    monkeypatch.setenv("NW_REFUND_API_TOKEN", "super-secret-token-123")
    card = agent_card(AGENT_YAML)
    assert "${env:NW_REFUND_API_TOKEN:-demo-refund-token}" in card
    assert "super-secret-token-123" not in card


# -- agent scope ----------------------------------------------------------------

def test_allowed_tools_hides_and_denies(monkeypatch, audit_file):
    monkeypatch.setenv("ACCEL_AGENT__SCOPE__ALLOWED_TOOLS", '["lookup_order"]')
    client = FakeClient(agent_script=[
        resp(tool_use("create_refund_request", {"order_id": "NW-10001", "reason": "x"}), stop_reason="tool_use"),
        resp(text("I can't open refunds here.")),
    ])
    agent = Agent.from_file(AGENT_YAML, client=client)
    result = agent.run("refund NW-10001")
    assert [t["name"] for t in client.beta.messages.calls[0]["tools"]] == ["lookup_order"]
    assert result.tool_calls[0].is_error
    call = [r for r in read_log(audit_file) if r["action"] == "agent.tool_call"][0]
    assert call["outcome"] == "denied"


def test_allowed_tools_must_name_configured_tools(monkeypatch):
    monkeypatch.setenv("ACCEL_AGENT__SCOPE__ALLOWED_TOOLS", '["nope"]')
    with pytest.raises(ConfigError, match="nope"):
        Agent.from_file(AGENT_YAML, client=FakeClient())


def test_scope_params_are_enforced_by_handler(monkeypatch):
    monkeypatch.setenv("ACCEL_AGENT__SCOPE__PARAMS", '{"refund_window_days": 5}')
    agent = Agent.from_file(AGENT_YAML, client=FakeClient(agent_script=[
        resp(tool_use("create_refund_request", {"order_id": "NW-10001", "reason": "fit"}), stop_reason="tool_use"),
        resp(text("Not eligible.")),
    ]))
    call = agent.run("refund").tool_calls[0]
    assert call.is_error and "window 5 days" in call.output


# -- audit trail ----------------------------------------------------------------

def test_agent_run_writes_identity_data_and_actions(audit_file):
    agent = Agent.from_file(AGENT_YAML, client=FakeClient(agent_script=[
        resp(tool_use("lookup_order", {"order_id": "NW-10001"}), stop_reason="tool_use"),
        resp(text("Delivered.")),
    ]))
    result = agent.run("where is NW-10001?", on_behalf_of="customer-42")
    rows = read_log(audit_file, run_id=result.run_id)
    assert [r["action"] for r in rows] == ["agent.run_start", "agent.tool_call", "agent.run_end"]
    assert all(r["identity"] == {"principal": "svc-order-support", "source": "config", "on_behalf_of": "customer-42"} for r in rows)
    assert rows[1]["data_touched"] == ["orders.json#NW-10001"]
    assert rows[1]["detail"]["tool"] == "lookup_order"
    assert rows[2]["data_touched"] == ["orders.json#NW-10001"] and rows[2]["detail"]["stop_reason"] == "end_turn"


def test_each_run_gets_its_own_run_id(audit_file):
    agent = Agent.from_file(AGENT_YAML, client=FakeClient(agent_script=[resp(text("a")), resp(text("b"))]))
    assert agent.run("1").run_id != agent.run("2").run_id


def test_identity_falls_back_to_process_user(tmp_path):
    log = AuditLog.from_config({"name": "x", "audit": {"enabled": True, "path": str(tmp_path / "a.jsonl"),
                                                       "identity": None, "max_detail_chars": 50}}, asset="agent")
    assert log.identity["source"] == "process" and "@" in log.identity["principal"]


def test_audit_truncates_and_can_be_disabled(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl", "agent", "x", {"principal": "p"}, max_detail_chars=10)
    entry = log.record("act", detail={"output": "y" * 100})
    assert entry["detail"]["output"].startswith("y" * 10) and "more chars" in entry["detail"]["output"]
    assert AuditLog(None, "agent", "x", {}).record("act") is None


def test_redaction_covers_registered_secrets():
    register_secret("hunter2-abc")
    from accelerator.credentials import redact
    assert redact({"a": ["token hunter2-abc"]}) == {"a": [f"token {REDACTED}"]}


def test_mcp_calls_are_audited_with_paths(audit_file):
    import asyncio
    server = load_server(EXAMPLES / "docs-mcp" / "server.yaml")
    asyncio.run(server.call_tool("read_document", {"path": "handbook/refund-policy.md"}))
    with pytest.raises(Exception):
        asyncio.run(server.call_tool("read_document", {"path": "handbook/../x.md"}))
    rows = read_log(audit_file)
    assert rows[0]["action"] == "mcp.read_document" and rows[0]["data_touched"] == ["handbook/refund-policy.md"]
    assert rows[0]["identity"]["principal"] == "svc-team-docs-mcp"
    assert rows[1]["outcome"] == "error" and "not allowed" in rows[1]["detail"]["error"]


def test_mcp_plugin_tool_uses_credential_and_audits(monkeypatch, audit_file):
    import asyncio
    monkeypatch.setenv("REVIEW_API_TOKEN", "review-secret-xyz")
    server = load_server(EXAMPLES / "docs-mcp" / "server.yaml")
    res = asyncio.run(server.call_tool("request_doc_review", {"path": "handbook/refund-policy.md", "note": "check dates"}))
    assert not res.is_error
    row = read_log(audit_file)[-1]
    assert row["action"] == "mcp.request_doc_review"
    assert set(row["data_touched"]) == {"handbook/refund-policy.md", "review-api:POST /reviews"}
    assert "review-secret-xyz" not in audit_file.read_text()


def test_eval_run_keeps_one_trail_with_agent_records(tmp_path, audit_file):
    for d in ("support-agent", "support-agent-evals"):
        shutil.copytree(EXAMPLES / d, tmp_path / d)
    suite = load_suite(tmp_path / "support-agent-evals" / "suite.yaml")
    agent = lambda kw: resp(text("I'm not sure."))
    judge = lambda kw: judge_response({c.id: 2 for c in suite.criteria})
    report = run_suite(suite, client=FakeClient(agent_script=agent, judge_script=judge), on_behalf_of="REL-7")
    rows = read_log(audit_file, run_id=report.run_id)
    actions = [r["action"] for r in rows]
    assert actions[0] == "eval.run_start" and actions[-1] == "eval.run_end"
    assert actions.count("eval.case") == 7 and actions.count("agent.run_start") == 7
    case = next(r for r in rows if r["action"] == "eval.case")
    assert case["data_touched"][0].startswith("dataset.jsonl#")
    assert {r["identity"]["principal"] for r in rows} == {"svc-order-support-evals"}
    assert all(r["identity"]["on_behalf_of"] == "REL-7" for r in rows)
    assert report.audit_log == str(audit_file) and report.identity["principal"] == "svc-order-support-evals"
    evaluate_gate(suite, report, None)
    assert read_log(audit_file, run_id=report.run_id)[-1]["action"] == "eval.gate"


# -- asset cards ------------------------------------------------------------------

def test_agent_card_covers_every_required_section():
    card = agent_card(AGENT_YAML)
    for heading in ("Environment assumptions", "Expected inputs", "Scope", "Credentials (by reference)",
                    "Failure modes", "Eval that defines working", "Audit bundle"):
        assert f"## {heading}" in card
    assert "svc-order-support" in card and "orders.json" in card


def test_mcp_card_covers_scope_inputs_failures_audit():
    card = mcp_card(EXAMPLES / "docs-mcp" / "server.yaml")
    for heading in ("Scope boundaries", "Expected inputs per tool", "Failure modes", "Audit bundle", "Credentials (by reference)"):
        assert f"## {heading}" in card
    assert "### `request_doc_review`" in card and "${env:REVIEW_API_TOKEN:-demo-review-token}" in card


def test_eval_card_covers_rubric_scores_baseline(tmp_path):
    for d in ("support-agent", "support-agent-evals"):
        shutil.copytree(EXAMPLES / d, tmp_path / d)
    path = tmp_path / "support-agent-evals" / "suite.yaml"
    card = eval_card(path)
    for heading in ("Rubric logic", "What the scores mean", "Thresholds", "Pinned baseline", "Audit bundle"):
        assert f"## {heading}" in card
    assert "No baseline pinned" in card
    suite = load_suite(path)
    suite.baseline_path.write_text(json.dumps({"suite_hash": suite.hash, "model": "m", "score": 0.9, "pass_rate": 0.8,
                                               "judge_model": "j", "pinned_at": "2026-12-01", "cases": {}}))
    assert "scores are comparable" in eval_card(path)


def test_validate_requires_card_fields(tmp_path):
    from accelerator.validate import validate
    shutil.copytree(EXAMPLES / "support-agent", tmp_path / "a")
    cfg = tmp_path / "a" / "agent.yaml"
    cfg.write_text(cfg.read_text().replace("  eval_suite: ../support-agent-evals/suite.yaml\n", ""))
    (_, _, findings), = validate(tmp_path / "a")
    assert any(f.level == "error" and "card.eval_suite" in f.message for f in findings)
