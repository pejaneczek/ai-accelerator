"""LLM judge: grades one answer against the rubric with structured output."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from accelerator.evals.suite import Case, Criterion

MAX_SCORE = 4

JUDGE_SYSTEM = """You grade answers produced by an AI agent against a fixed rubric.

Score each criterion independently on an integer scale from 0 to 4:
0 = absent or wrong, 1 = mostly wrong, 2 = partially meets it, 3 = meets it with minor gaps, 4 = fully meets it.
Judge only what the answer and the recorded tool calls show. When a reference answer is given, treat it as the
expected substance, not the required wording. Write the rationale before you settle on the score, and keep it to
one or two sentences. Return one entry for every criterion id you are given, and no others."""


class CriterionScore(BaseModel):
    id: str
    rationale: str
    score: int


class Verdict(BaseModel):
    criteria: list[CriterionScore]


@dataclass
class Grade:
    score: float  # weighted, 0-1
    criteria: dict[str, dict[str, Any]]
    error: str | None = None


def _schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "criteria": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"id": {"type": "string"}, "rationale": {"type": "string"}, "score": {"type": "integer"}},
                    "required": ["id", "rationale", "score"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["criteria"],
        "additionalProperties": False,
    }


def build_prompt(case: Case, answer: str, tool_calls: list[dict[str, Any]], criteria: list[Criterion], instructions: str) -> str:
    rubric = "\n".join(f"- id: {c.id} (weight {c.weight:g})\n  {c.description}" for c in criteria)
    parts = [
        f"<task>\n{case.input}\n</task>",
        f"<reference_answer>\n{case.reference}\n</reference_answer>" if case.reference else "",
        f"<tool_calls>\n{json.dumps(tool_calls, indent=1, default=str)[:20000]}\n</tool_calls>",
        f"<agent_answer>\n{answer}\n</agent_answer>",
        f"<rubric>\n{rubric}\n</rubric>",
        f"<rubric_notes>\n{instructions}\n</rubric_notes>" if instructions else "",
    ]
    return "\n\n".join(p for p in parts if p)


def grade(client: Any, model: str, effort: str, case: Case, answer: str, tool_calls: list[dict[str, Any]],
          criteria: list[Criterion], instructions: str = "") -> Grade:
    response = client.messages.create(
        model=model,
        max_tokens=16000,
        system=JUDGE_SYSTEM,
        messages=[{"role": "user", "content": build_prompt(case, answer, tool_calls, criteria, instructions)}],
        thinking={"type": "adaptive"},
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": _schema()}},
    )
    if response.stop_reason in ("refusal", "max_tokens"):
        return Grade(0.0, {}, error=f"judge stopped: {response.stop_reason}")
    text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), "")
    try:
        verdict = Verdict.model_validate_json(text)
    except ValidationError as e:
        return Grade(0.0, {}, error=f"judge output invalid: {e.errors()[0]['msg']}")

    by_id = {c.id: c for c in verdict.criteria}
    scored: dict[str, dict[str, Any]] = {}
    total = weight_sum = 0.0
    missing = []
    for c in criteria:
        got = by_id.get(c.id)
        if got is None:
            missing.append(c.id)
            s, why = 0, "judge returned no score"
        else:
            s, why = max(0, min(MAX_SCORE, got.score)), got.rationale
        scored[c.id] = {"score": s, "rationale": why}
        total += c.weight * s / MAX_SCORE
        weight_sum += c.weight
    return Grade(total / weight_sum, scored, error=f"judge skipped criteria {missing}" if missing else None)
