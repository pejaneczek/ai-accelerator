"""Run a suite against its target agent and score every case."""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import anthropic

from accelerator.agent import Agent, AgentResult
from accelerator.audit import AuditLog
from accelerator.evals.judge import grade
from accelerator.evals.suite import Case, Suite

log = logging.getLogger("accelerator.evals")


@dataclass
class CaseResult:
    id: str
    score: float
    passed: bool
    answer: str = ""
    stop_reason: str = ""
    checks_failed: list[str] = field(default_factory=list)
    criteria: dict[str, dict[str, Any]] = field(default_factory=dict)
    error: str | None = None


@dataclass
class RunReport:
    suite: str
    suite_hash: str
    model: str
    judge_model: str
    score: float
    pass_rate: float
    cases: list[CaseResult]
    started_at: str
    run_id: str = ""
    audit_log: str | None = None
    identity: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> "RunReport":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        d["cases"] = [CaseResult(**c) for c in d["cases"]]
        return cls(**d)


def run_checks(case: Case, result: AgentResult) -> list[str]:
    """Deterministic checks. Any failure zeroes the case score."""
    failed = []
    text = result.text.lower()
    called = {c.name for c in result.tool_calls}  # attempted calls count, even if the tool returned an error
    for s in case.checks.get("must_contain", []):
        if s.lower() not in text:
            failed.append(f"must_contain: {s!r}")
    for s in case.checks.get("must_not_contain", []):
        if s.lower() in text:
            failed.append(f"must_not_contain: {s!r}")
    for t in case.checks.get("tools_called", []):
        if t not in called:
            failed.append(f"tools_called: {t}")
    for t in case.checks.get("tools_not_called", []):
        if t in called:
            failed.append(f"tools_not_called: {t}")
    return failed


def run_case(agent: Agent, suite: Suite, case: Case, judge_client: Any, audit: AuditLog | None = None) -> CaseResult:
    audit = audit or AuditLog(None, "eval-suite", suite.name, {})
    with audit.action("eval.case", {"case": case.id}) as act:
        act.touch(f"{suite.config['dataset']}#{case.id}")
        res = _run_case(agent, suite, case, judge_client, audit.run_id)
        act.detail.update({"score": res.score, "passed": res.passed, "checks_failed": res.checks_failed,
                           "criteria": res.criteria, "error": res.error})
        act.outcome = "pass" if res.passed else "fail"
        return res


def _run_case(agent: Agent, suite: Suite, case: Case, judge_client: Any, run_id: str) -> CaseResult:
    threshold = suite.config["case_pass_threshold"]
    try:
        result = agent.run(case.input, run_id=run_id)
    except anthropic.APIError as e:
        log.error("case %s: agent call failed: %s", case.id, e)
        return CaseResult(case.id, 0.0, False, error=f"agent error: {type(e).__name__}: {e}")
    checks_failed = run_checks(case, result)
    if result.stop_reason not in ("end_turn", "stop_sequence"):
        checks_failed.append(f"stop_reason: {result.stop_reason}")
    tool_calls = [{"name": c.name, "input": c.input, "is_error": c.is_error, "output": c.output[:2000]} for c in result.tool_calls]
    try:
        g = grade(judge_client, suite.config["judge"]["model"], suite.config["judge"]["effort"], case,
                  result.text, tool_calls, suite.criteria, suite.rubric_instructions)
    except anthropic.APIError as e:
        return CaseResult(case.id, 0.0, False, result.text, result.stop_reason, checks_failed, error=f"judge error: {e}")
    score = 0.0 if checks_failed else g.score
    return CaseResult(case.id, round(score, 4), score >= threshold and g.error is None, result.text,
                      result.stop_reason, checks_failed, g.criteria, g.error)


def run_suite(suite: Suite, model: str | None = None, client: Any | None = None, judge_client: Any | None = None,
              on_behalf_of: str | None = None) -> RunReport:
    """Run every case. The eval's audit log receives the agent's records too, under one run_id."""
    client = client or anthropic.Anthropic()
    audit = AuditLog.from_config(suite.config, asset="eval-suite", on_behalf_of=on_behalf_of)
    from accelerator.agent.spec import AGENT_SPEC
    from accelerator.config import load_config

    agent_cfg = load_config(AGENT_SPEC, suite.agent_config_path)
    agent = Agent(agent_cfg, client=client, model=model, audit=audit.child("agent", agent_cfg["name"]))
    judge_client = judge_client or client
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    audit.record("eval.run_start", data=[suite.config["dataset"], suite.config["rubric"]],
                 detail={"model": agent.model, "judge_model": suite.config["judge"]["model"],
                         "suite_hash": suite.hash, "cases": len(suite.cases)})
    with ThreadPoolExecutor(max_workers=max(1, suite.config["concurrency"])) as pool:
        results = list(pool.map(lambda c: run_case(agent, suite, c, judge_client, audit), suite.cases))
    n = len(results)
    score = round(sum(r.score for r in results) / n, 4)
    pass_rate = round(sum(r.passed for r in results) / n, 4)
    audit.record("eval.run_end", detail={"model": agent.model, "score": score, "pass_rate": pass_rate})
    return RunReport(
        suite=suite.name,
        suite_hash=suite.hash,
        model=agent.model,
        judge_model=suite.config["judge"]["model"],
        score=score,
        pass_rate=pass_rate,
        cases=results,
        started_at=started,
        run_id=audit.run_id,
        audit_log=str(audit.path) if audit.path else None,
        identity=audit.identity,
    )
