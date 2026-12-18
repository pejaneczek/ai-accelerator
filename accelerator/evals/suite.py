"""Loading the dataset and rubric that ship together as one suite."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from accelerator.config import ConfigError, load_config, resolve_path
from accelerator.evals.spec import EVAL_SPEC

JUDGE_PROMPT_VERSION = "1"  # bump when judge.py's grading prompt changes: it invalidates baselines
CHECK_KEYS = {"must_contain", "must_not_contain", "tools_called", "tools_not_called"}


@dataclass
class Criterion:
    id: str
    description: str
    weight: float = 1.0


@dataclass
class Case:
    id: str
    input: str
    reference: str | None = None
    checks: dict[str, list[str]] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)


@dataclass
class Suite:
    config: dict[str, Any]
    cases: list[Case]
    criteria: list[Criterion]
    rubric_instructions: str
    hash: str

    @property
    def name(self) -> str:
        return self.config["name"]

    @property
    def agent_config_path(self) -> Path:
        return resolve_path(self.config, self.config["target"]["agent_config"])

    @property
    def baseline_path(self) -> Path:
        return resolve_path(self.config, self.config["baseline"])


def load_dataset(path: Path) -> list[Case]:
    if not path.is_file():
        raise ConfigError(f"dataset not found: {path}. The dataset and rubric must ship together.")
    cases: list[Case] = []
    seen: set[str] = set()
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise ConfigError(f"{path}:{n}: invalid JSON: {e}") from e
        for key in ("id", "input"):
            if key not in row:
                raise ConfigError(f"{path}:{n}: missing '{key}'")
        if row["id"] in seen:
            raise ConfigError(f"{path}:{n}: duplicate case id '{row['id']}'")
        seen.add(row["id"])
        checks = row.get("checks") or {}
        bad = set(checks) - CHECK_KEYS
        if bad:
            raise ConfigError(f"{path}:{n}: unknown checks {sorted(bad)}. Allowed: {sorted(CHECK_KEYS)}")
        cases.append(Case(id=str(row["id"]), input=row["input"], reference=row.get("reference"), checks=checks, tags=row.get("tags", [])))
    if not cases:
        raise ConfigError(f"{path}: dataset is empty")
    return cases


def load_rubric(path: Path) -> tuple[list[Criterion], str]:
    if not path.is_file():
        raise ConfigError(f"rubric not found: {path}. The dataset and rubric must ship together.")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: invalid YAML: {e}") from e
    raw = data.get("criteria") or []
    if not raw:
        raise ConfigError(f"{path}: rubric needs at least one entry under 'criteria'")
    criteria = []
    for i, c in enumerate(raw):
        if "id" not in c or "description" not in c:
            raise ConfigError(f"{path}: criteria[{i}] needs 'id' and 'description'")
        weight = float(c.get("weight", 1.0))
        if weight <= 0:
            raise ConfigError(f"{path}: criteria[{i}] weight must be positive")
        criteria.append(Criterion(str(c["id"]), str(c["description"]).strip(), weight))
    if len({c.id for c in criteria}) != len(criteria):
        raise ConfigError(f"{path}: criterion ids must be unique")
    return criteria, str(data.get("instructions", "")).strip()


def load_suite(path: str | Path) -> Suite:
    cfg = load_config(EVAL_SPEC, path)
    dataset_path = resolve_path(cfg, cfg["dataset"])
    rubric_path = resolve_path(cfg, cfg["rubric"])
    cases = load_dataset(dataset_path)
    criteria, instructions = load_rubric(rubric_path)
    h = hashlib.sha256()
    for part in (dataset_path.read_bytes(), rubric_path.read_bytes(), cfg["judge"]["model"].encode(), JUDGE_PROMPT_VERSION.encode()):
        h.update(hashlib.sha256(part).digest())
    return Suite(config=cfg, cases=cases, criteria=criteria, rubric_instructions=instructions, hash=h.hexdigest()[:16])
