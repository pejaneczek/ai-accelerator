"""Eval Suite configuration."""

from accelerator.audit import audit_settings
from accelerator.config import ConfigSpec, Setting

EVAL_SPEC = ConfigSpec(
    asset="eval-suite",
    env_prefix="ACCEL_EVAL",
    env_example="GATE__TOLERANCE=0.05",
    settings=[
        Setting("name", None, "Suite identifier, used in reports and the baseline file.", (str,), required=True),
        Setting("target.agent_config", None, "Path to the agent.yaml this suite proves works (relative to suite.yaml).", (str,), required=True),
        Setting("dataset", "dataset.jsonl", "Graded test set: one JSON object per line with id, input, optional reference, checks, tags.", (str,)),
        Setting("rubric", "rubric.yaml", "Judge rubric: weighted criteria scored 0-4. Shipped with the dataset; they are hashed together.", (str,)),
        Setting("baseline", "baseline.json", "Pinned baseline written by `accelerator eval pin` and read by `accelerator eval gate`.", (str,)),
        Setting("judge.model", "claude-opus-5-5", "Model that grades answers against the rubric. Changing it invalidates the pinned baseline.", (str,)),
        Setting("judge.effort", "high", "Judge thinking depth.", (str,), choices=("low", "medium", "high", "xhigh", "max")),
        Setting("case_pass_threshold", 0.7, "A case passes when its score (0-1) is at least this.", (int, float)),
        Setting("concurrency", 4, "Cases run in parallel.", (int,)),
        Setting("gate.tolerance", 0.02, "The candidate may score at most this far below the pinned baseline score and still pass.", (int, float)),
        Setting("gate.min_pass_rate", None, "Optional absolute floor on the fraction of passing cases (0-1).", (int, float)),
        Setting("gate.max_regressed_cases", None, "Optional cap on cases that passed at baseline and fail with the candidate.", (int,)),
        Setting(
            "card.score_meaning", "",
            "What a score means for this asset in plain words, e.g. 'below 0.8 customers get wrong refund decisions'. "
            "The generic scoring rules are added to the card automatically.",
            (str,),
        ),
        *audit_settings(),
    ],
)
