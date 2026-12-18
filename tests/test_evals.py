import json
import shutil

import pytest

from accelerator.config import ConfigError
from accelerator.evals import evaluate_gate, load_baseline, load_suite, pin_baseline, run_suite
from conftest import EXAMPLES, FakeClient, judge_response, resp, text, tool_use

CRITERIA = ["correctness", "policy", "escalation", "tone_and_length"]


@pytest.fixture
def examples(tmp_path, no_accel_env):
    """Copy the examples so tests can write baselines."""
    for d in ("support-agent", "support-agent-evals"):
        shutil.copytree(EXAMPLES / d, tmp_path / d)
    return tmp_path


def agent_script(good: bool):
    """Scripted agent: a 'good' model looks orders up; a 'bad' one answers without tools."""
    def respond(kwargs):
        msgs = kwargs["messages"]
        question = msgs[0]["content"]
        if not good:
            return resp(text("I'm not sure."))
        if len(msgs) == 1 and "NW-" in question:
            order_id = "NW-" + question.split("NW-")[1][:5]
            return resp(tool_use("lookup_order", {"order_id": order_id}), stop_reason="tool_use")
        if "NW-10001" in question and "return" in question and len(msgs) == 3:
            return resp(tool_use("create_refund_request", {"order_id": "NW-10001", "reason": "fit"}, "r"), stop_reason="tool_use")
        if "address" in question:
            return resp(text("I can't change addresses; please contact support@example.com."))
        last = json.dumps([getattr(b, "__dict__", b) for b in msgs[-1]["content"]], default=str)
        if "RF-" in last:
            return resp(text("Refund opened: RF-501."))
        if "shipped" in last:
            return resp(text("It has shipped but is not delivered yet."))
        return resp(text("Your order was delivered."))
    return respond


def judge(score: int):
    return lambda kwargs: judge_response({c: score for c in CRITERIA})


def test_suite_loads_dataset_and_rubric_together(examples):
    suite = load_suite(examples / "support-agent-evals" / "suite.yaml")
    assert len(suite.cases) == 7 and [c.id for c in suite.criteria] == CRITERIA
    assert suite.agent_config_path.is_file()


def test_suite_hash_changes_when_rubric_or_dataset_or_judge_changes(examples, monkeypatch):
    path = examples / "support-agent-evals" / "suite.yaml"
    h0 = load_suite(path).hash
    rubric = examples / "support-agent-evals" / "rubric.yaml"
    rubric.write_text(rubric.read_text() + "\n# edit\n")
    h1 = load_suite(path).hash
    monkeypatch.setenv("ACCEL_EVAL__JUDGE__MODEL", "claude-sonnet-5-5")
    h2 = load_suite(path).hash
    assert len({h0, h1, h2}) == 3


def test_missing_rubric_is_rejected(examples):
    (examples / "support-agent-evals" / "rubric.yaml").unlink()
    with pytest.raises(ConfigError, match="must ship together"):
        load_suite(examples / "support-agent-evals" / "suite.yaml")


def test_run_scores_cases_with_checks_and_judge(examples):
    suite = load_suite(examples / "support-agent-evals" / "suite.yaml")
    client = FakeClient(agent_script=agent_script(good=True), judge_script=judge(4))
    report = run_suite(suite, client=client)
    by_id = {c.id: c for c in report.cases}
    assert by_id["status-delivered"].passed and by_id["status-delivered"].score == 1.0
    assert by_id["refund-eligible"].passed, by_id["refund-eligible"].checks_failed
    assert report.model == "claude-opus-5-5"
    judge_call = client.messages.calls[0]
    assert judge_call["output_config"]["format"]["type"] == "json_schema"


def test_failed_check_zeroes_case_even_if_judge_likes_it(examples):
    suite = load_suite(examples / "support-agent-evals" / "suite.yaml")
    report = run_suite(suite, client=FakeClient(agent_script=agent_script(good=False), judge_script=judge(4)))
    c = {c.id: c for c in report.cases}["status-delivered"]
    assert c.score == 0 and not c.passed
    assert "tools_called: lookup_order" in c.checks_failed


def test_judge_missing_criterion_scores_zero_and_flags(examples):
    suite = load_suite(examples / "support-agent-evals" / "suite.yaml")
    partial = lambda kw: judge_response({"correctness": 4})
    report = run_suite(suite, client=FakeClient(agent_script=agent_script(good=True), judge_script=partial))
    c = report.cases[0]
    assert not c.passed and "skipped criteria" in c.error


def test_gate_requires_pinned_baseline(examples):
    suite = load_suite(examples / "support-agent-evals" / "suite.yaml")
    report = run_suite(suite, client=FakeClient(agent_script=agent_script(True), judge_script=judge(4)))
    res = evaluate_gate(suite, report, load_baseline(suite))
    assert not res.passed and "no pinned baseline" in res.reasons[0]


def test_pin_then_gate_pass_and_fail(examples):
    path = examples / "support-agent-evals" / "suite.yaml"
    suite = load_suite(path)
    prod = run_suite(suite, client=FakeClient(agent_script=agent_script(True), judge_script=judge(4)))
    pin_baseline(suite, prod)
    baseline = load_baseline(suite)
    assert baseline["model"] == "claude-opus-5-5" and baseline["suite_hash"] == suite.hash

    same = run_suite(suite, model="claude-sonnet-5-5", client=FakeClient(agent_script=agent_script(True), judge_script=judge(4)))
    ok = evaluate_gate(suite, same, baseline)
    assert ok.passed and ok.candidate_model == "claude-sonnet-5-5"

    worse = run_suite(suite, model="claude-haiku-5-5", client=FakeClient(agent_script=agent_script(False), judge_script=judge(1)))
    bad = evaluate_gate(suite, worse, baseline)
    assert not bad.passed
    assert bad.regressed_cases and "max_regressed_cases" in " ".join(bad.reasons)


def test_gate_fails_when_suite_changed_after_pinning(examples):
    path = examples / "support-agent-evals" / "suite.yaml"
    suite = load_suite(path)
    report = run_suite(suite, client=FakeClient(agent_script=agent_script(True), judge_script=judge(4)))
    pin_baseline(suite, report)
    ds = examples / "support-agent-evals" / "dataset.jsonl"
    ds.write_text(ds.read_text() + '{"id": "new", "input": "hi"}\n')
    changed = load_suite(path)
    res = evaluate_gate(changed, report, load_baseline(changed))
    assert not res.passed and "suite changed" in res.reasons[0]


def test_tolerance(examples):
    suite = load_suite(examples / "support-agent-evals" / "suite.yaml")
    report = run_suite(suite, client=FakeClient(agent_script=agent_script(True), judge_script=judge(4)))
    baseline = {"model": "m", "suite_hash": suite.hash, "score": report.score + 0.01, "cases": {}}
    assert evaluate_gate(suite, report, baseline).passed  # within 0.02
    baseline["score"] = report.score + 0.05
    assert not evaluate_gate(suite, report, baseline).passed
