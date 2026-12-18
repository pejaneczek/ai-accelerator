"""Deployment gate: a model version goes live only if it holds the pinned baseline.

    accelerator eval pin  suite.yaml            # record the current production score
    accelerator eval gate suite.yaml --model X  # candidate must hold that score

The baseline stores the suite hash (dataset + rubric + judge model + judge
prompt version). If any of those changed since pinning, scores are not
comparable and the gate fails until someone re-pins on purpose.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from accelerator import __version__
from accelerator.audit import AuditLog
from accelerator.evals.runner import RunReport
from accelerator.evals.suite import Suite


@dataclass
class GateResult:
    passed: bool
    candidate_model: str
    baseline_model: str | None
    candidate_score: float
    baseline_score: float | None
    reasons: list[str] = field(default_factory=list)
    regressed_cases: list[str] = field(default_factory=list)

    def summary(self) -> str:
        verdict = "PASS" if self.passed else "FAIL"
        lines = [
            f"Gate {verdict}: candidate {self.candidate_model} scored {self.candidate_score:.3f}"
            + (f" vs pinned {self.baseline_score:.3f} ({self.baseline_model})" if self.baseline_score is not None else ""),
        ]
        lines += [f"  - {r}" for r in self.reasons]
        if self.regressed_cases:
            lines.append(f"  regressed cases: {', '.join(self.regressed_cases)}")
        return "\n".join(lines)


def pin_baseline(suite: Suite, report: RunReport, note: str = "") -> dict[str, Any]:
    if report.suite_hash != suite.hash:
        raise ValueError("report was produced by a different version of this suite; re-run before pinning")
    baseline = {
        "suite": suite.name,
        "suite_hash": suite.hash,
        "model": report.model,
        "judge_model": report.judge_model,
        "score": report.score,
        "pass_rate": report.pass_rate,
        "cases": {c.id: {"score": c.score, "passed": c.passed} for c in report.cases},
        "pinned_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "accelerator_version": __version__,
        "note": note,
    }
    suite.baseline_path.write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    AuditLog.from_config(suite.config, asset="eval-suite", run_id=report.run_id or None).record(
        "eval.pin", data=[suite.config["baseline"]],
        detail={"model": report.model, "score": report.score, "suite_hash": suite.hash, "note": note},
    )
    return baseline


def load_baseline(suite: Suite) -> dict[str, Any] | None:
    p: Path = suite.baseline_path
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def evaluate_gate(suite: Suite, report: RunReport, baseline: dict[str, Any] | None) -> GateResult:
    res = _evaluate_gate(suite, report, baseline)
    AuditLog.from_config(suite.config, asset="eval-suite", run_id=report.run_id or None).record(
        "eval.gate", data=[suite.config["baseline"]], outcome="pass" if res.passed else "fail",
        detail={"candidate_model": res.candidate_model, "candidate_score": res.candidate_score,
                "baseline_model": res.baseline_model, "baseline_score": res.baseline_score,
                "reasons": res.reasons, "regressed_cases": res.regressed_cases},
    )
    return res


def _evaluate_gate(suite: Suite, report: RunReport, baseline: dict[str, Any] | None) -> GateResult:
    g = suite.config["gate"]
    res = GateResult(True, report.model, None, report.score, None)
    if baseline is None:
        res.passed = False
        res.reasons.append(f"no pinned baseline at {suite.baseline_path}; run `accelerator eval pin` on the production model first")
        return res
    res.baseline_model, res.baseline_score = baseline["model"], baseline["score"]
    if baseline["suite_hash"] != suite.hash:
        res.passed = False
        res.reasons.append(
            f"suite changed since the baseline was pinned (hash {baseline['suite_hash']} -> {suite.hash}); "
            "re-pin on the production model before gating"
        )
        return res
    floor = baseline["score"] - g["tolerance"]
    if report.score < floor:
        res.passed = False
        res.reasons.append(f"score {report.score:.3f} is below baseline {baseline['score']:.3f} minus tolerance {g['tolerance']}")
    else:
        res.reasons.append(f"score {report.score:.3f} >= floor {floor:.3f}")
    if g["min_pass_rate"] is not None and report.pass_rate < g["min_pass_rate"]:
        res.passed = False
        res.reasons.append(f"pass rate {report.pass_rate:.2%} is below min_pass_rate {g['min_pass_rate']:.2%}")
    base_cases = baseline.get("cases", {})
    res.regressed_cases = sorted(c.id for c in report.cases if base_cases.get(c.id, {}).get("passed") and not c.passed)
    if g["max_regressed_cases"] is not None and len(res.regressed_cases) > g["max_regressed_cases"]:
        res.passed = False
        res.reasons.append(f"{len(res.regressed_cases)} cases regressed; max_regressed_cases is {g['max_regressed_cases']}")
    return res
