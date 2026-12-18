"""Asset cards: one generated ASSET.md per asset covering what a reviewer needs.

  * what is parameterized (scope, paths, thresholds, credentials *by reference*)
  * what is documented (environment, expected inputs, failure modes, the eval / rubric / baseline)
  * what is bundled for audit (identity, data touched, where the action log goes)

Cards are generated from the config and the code, so they cannot drift. They
read the config with references unresolved: secrets never appear in a card.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

from accelerator.config import load_config, resolve_path

AUDIT_FIELDS = (
    "Each record is one JSON line with `ts`, `run_id`, `asset`, `asset_name`, `identity` "
    "(principal, source, on_behalf_of), `action`, `outcome`, `data_touched` and `detail` "
    "(inputs/outputs truncated, credential values redacted)."
)


def _bullets(items: list[str], empty: str = "_Not declared._") -> list[str]:
    return [f"- {i}" for i in items] if items else [empty]


def _code(v: Any) -> str:
    return f"`{json.dumps(v) if not isinstance(v, str) else v}`"


def _kv_table(rows: Mapping[str, Any], head=("Setting", "Value")) -> list[str]:
    out = [f"| {head[0]} | {head[1]} |", "|---|---|"]
    out += [f"| `{k}` | {_code(v)} |" for k, v in rows.items()]
    return out


def _credentials_section(raw_creds: Mapping[str, str]) -> list[str]:
    lines = ["## Credentials (by reference)", ""]
    if not raw_creds:
        return lines + ["_None. This asset needs no secrets._", ""]
    lines += ["Resolved at load time; values are never stored in config, cards or audit logs.", "",
              "| Name | Reference |", "|---|---|"]
    lines += [f"| `{k}` | `{v}` |" for k, v in raw_creds.items()]
    return lines + [""]


def _audit_section(raw: Mapping[str, Any], data_accessed: list[str] | None = None) -> list[str]:
    a = raw["audit"]
    lines = ["## Audit bundle", ""]
    if not a["enabled"]:
        return lines + ["**Audit logging is disabled** (`audit.enabled: false`).", ""]
    identity = a["identity"] or "the OS user and host running the process (set `audit.identity` for a service account)"
    where = f"`{a['path']}` (relative to the config file)" if a["sink"] == "file" else \
        f"{a['sink']} as JSON lines, for the platform's log collector"
    lines += [
        f"- **Identity acted under:** {identity}",
        f"- **Action log:** {where}",
        f"- **Record format:** {AUDIT_FIELDS}",
    ]
    if data_accessed is not None:
        lines += ["- **Data this asset is declared to touch:**"] + [f"  - {d}" for d in data_accessed or ["_not declared_"]]
    return lines + [""]


# -- agent ------------------------------------------------------------------

def agent_card(path: str | Path) -> str:
    from accelerator.agent.loop import HANDLED_FAILURES
    from accelerator.agent.spec import AGENT_SPEC

    raw = load_config(AGENT_SPEC, path, resolve_refs=False)
    c = raw["card"]
    allowed = raw["scope"]["allowed_tools"]
    lines = [f"# Agent: {raw['name']}", "", raw["description"] or "", "",
             "## Environment assumptions", "", *_bullets(c["environment"]), "",
             "## Configuration in effect", "",
             *_kv_table({k: raw[k] for k in ("model", "effort", "max_tokens", "max_turns", "fallbacks")}), "",
             f"System prompt: `{raw['system_prompt']['template']}` with variables "
             f"{', '.join(f'`{k}`' for k in raw['system_prompt']['variables']) or '_none_'}.", "",
             "## Expected inputs", "", c["expected_inputs"] or "_Not declared._", "",
             "### Tools", "", "| Tool | Enabled | Inputs | Description |", "|---|---|---|---|"]
    for t in raw["tools"]:
        props = t.get("input_schema", {}).get("properties", {})
        req = set(t.get("input_schema", {}).get("required", []))
        inputs = "<br>".join(f"`{n}`{'*' if n in req else ''}: {p.get('description', p.get('type', ''))}" for n, p in props.items()) or "_none_"
        enabled = "yes" if allowed is None or t["name"] in allowed else "**no** (scope)"
        lines.append(f"| `{t['name']}` | {enabled} | {inputs} | {' '.join(t.get('description', '').split())} |")
    lines += ["", "`*` = required.", "", "## Scope", "",
              f"- **Allowed tools:** {'all configured tools' if allowed is None else ', '.join(f'`{a}`' for a in allowed) or '_none_'}",
              "- **Paths:** " + (", ".join(f"`{k}` → `{v}`" for k, v in raw["scope"]["paths"].items()) or "_none_"),
              "- **Params:** " + (", ".join(f"`{k}` = {_code(v)}" for k, v in raw["scope"]["params"].items()) or "_none_"), "",
              *_credentials_section(raw["credentials"]),
              "## Serving", "",
              f"`accelerator agent serve` exposes `GET /healthz`, `GET /readyz` and `POST /v1/run` on port "
              f"{raw['service']['port']}. " + (
                  f"Callers authenticate with a bearer token: `{raw['service']['auth_token']}`."
                  if raw["service"]["auth_token"] else
                  ("**Unauthenticated** (development only)." if raw["service"]["allow_unauthenticated"]
                   else "**No `service.auth_token` set**, so the service refuses to start.")),
              f"Limits: {raw['service']['max_input_chars']} input characters, {raw['service']['max_concurrency']} concurrent runs per process.", "",
              "## Failure modes", "", "Handled by the loop for every agent:", "", *_bullets(HANDLED_FAILURES), "",
              "Specific to this agent:", "", *_bullets(c["failure_modes"]), "",
              "## Eval that defines working", ""]
    if not c["eval_suite"]:
        lines += ["**No eval suite declared** (`card.eval_suite`).", ""]
    else:
        suite_path = resolve_path(raw, c["eval_suite"])
        lines += [f"Suite: `{c['eval_suite']}`", ""]
        if suite_path.is_file():
            lines += _baseline_summary(suite_path)
        else:
            lines += [f"_Suite file not found at {suite_path}._", ""]
    lines += _audit_section(raw, c["data_accessed"])
    return "\n".join(lines)


def _baseline_summary(suite_path: Path) -> list[str]:
    from accelerator.evals.gate import load_baseline
    from accelerator.evals.suite import load_suite

    suite = load_suite(suite_path)
    b = load_baseline(suite)
    lines = [f"- {len(suite.cases)} cases, {len(suite.criteria)} rubric criteria, suite hash `{suite.hash}`"]
    if b is None:
        lines.append("- **No baseline pinned yet.** The deployment gate will fail until one is.")
    else:
        stale = " **(stale: suite changed since pinning)**" if b["suite_hash"] != suite.hash else ""
        lines.append(f"- Pinned baseline: **{b['score']:.3f}** (pass rate {b['pass_rate']:.0%}) on `{b['model']}`, "
                     f"pinned {b['pinned_at']}{stale}")
    return lines + [""]


# -- MCP server -------------------------------------------------------------

def mcp_card(path: str | Path) -> str:
    from accelerator.mcp.server import HANDLED_FAILURES, load_server, tool_docs_markdown
    from accelerator.mcp.spec import MCP_SPEC

    raw = load_config(MCP_SPEC, path, resolve_refs=False)
    s, c = raw["scope"], raw["card"]
    tools_md = tool_docs_markdown(load_server(path)).split("\n", 2)[2]  # drop the H1
    lines = [f"# MCP server: {raw['name']}", "", raw["instructions"], "",
             "## Environment assumptions", "", *_bullets(c["environment"]), "",
             f"Transport: `{raw['transport']}`." + (
                 "" if raw["transport"] == "stdio" else
                 f" HTTP on port {raw['http']['port']} at `/mcp`, "
                 + (f"bearer token `{raw['http']['auth_token']}`" if raw["http"]["auth_token"] else "**no token configured**")
                 + f", {'stateless' if raw['http']['stateless'] else 'stateful'} sessions."),
             "The container image switches to streamable-http; see `deploy/`.", "",
             "## Scope boundaries", "", "Set by the installing team. Tools cannot reach anything outside these.", "",
             "| Root | Directory |", "|---|---|", *[f"| `{k}` | `{v}` |" for k, v in s["roots"].items()], "",
             *_kv_table({"scope.allow_write": s["allow_write"], "scope.allowed_extensions": s["allowed_extensions"],
                         "scope.max_file_bytes": s["max_file_bytes"], "scope.max_results": s["max_results"],
                         "tools.enabled": raw["tools"]["enabled"], "tools.plugins": raw["tools"]["plugins"]}), "",
             *_credentials_section(raw["credentials"]),
             "## Expected inputs per tool", "", re.sub(r"^## ", "### ", tools_md, flags=re.M), "",
             "## Failure modes", "", "Handled for every server:", "", *_bullets(HANDLED_FAILURES), "",
             "Specific to this server's plugins:", "", *_bullets(c["failure_modes"], "_None declared._"), "",
             *_audit_section(raw, [f"files under root `{k}` (`{v}`), recorded per call as `{k}/<path>`" for k, v in s["roots"].items()])]
    return "\n".join(lines)


# -- eval suite ---------------------------------------------------------------

SCORING_RULES = [
    "Each case first runs its deterministic checks (`must_contain`, `must_not_contain`, `tools_called`, `tools_not_called`) "
    "and requires the agent to finish normally. Any failure scores the case **0**.",
    "Otherwise the judge scores every rubric criterion 0-4 (0 absent/wrong, 2 partial, 4 fully met). Each score is "
    "divided by 4 and weighted; the case score is the weighted mean, from 0 to 1.",
    "A case passes when its score is at least `case_pass_threshold` and the judge returned every criterion.",
    "The suite score is the mean case score; the pass rate is the fraction of passing cases.",
]


def eval_card(path: str | Path) -> str:
    from accelerator.evals.gate import load_baseline
    from accelerator.evals.spec import EVAL_SPEC
    from accelerator.evals.suite import load_suite

    raw = load_config(EVAL_SPEC, path, resolve_refs=False)
    suite = load_suite(path)
    g = raw["gate"]
    tags = Counter(t for case in suite.cases for t in case.tags)
    checks = Counter(k for case in suite.cases for k in case.checks)
    b = load_baseline(suite)
    lines = [f"# Eval suite: {raw['name']}", "",
             f"Defines 'working' for the agent at `{raw['target']['agent_config']}`.", "",
             "## Dataset", "",
             f"- `{raw['dataset']}`: {len(suite.cases)} cases"
             + (f", tags: {', '.join(f'{t} ({n})' for t, n in tags.most_common())}" if tags else ""),
             f"- Deterministic checks used: {', '.join(f'{k} ({n})' for k, n in checks.items()) or '_none_'}",
             f"- {sum(1 for c in suite.cases if c.reference)} cases carry a reference answer for the judge", "",
             "## Rubric logic", "",
             f"`{raw['rubric']}`, graded by `{raw['judge']['model']}` at effort `{raw['judge']['effort']}`.", "",
             "| Criterion | Weight | What earns a 4 |", "|---|---|---|",
             *[f"| `{c.id}` | {c.weight:g} | {' '.join(c.description.split())} |" for c in suite.criteria], ""]
    if suite.rubric_instructions:
        lines += [f"Judge notes: {' '.join(suite.rubric_instructions.split())}", ""]
    lines += ["## What the scores mean", "", *_bullets(SCORING_RULES), "",
              f"For this asset: {raw['card']['score_meaning'] or '_not declared (`card.score_meaning`)._'}", "",
              "## Thresholds", "",
              *_kv_table({"case_pass_threshold": raw["case_pass_threshold"], "gate.tolerance": g["tolerance"],
                          "gate.min_pass_rate": g["min_pass_rate"], "gate.max_regressed_cases": g["max_regressed_cases"]}), "",
              "## Pinned baseline", ""]
    if b is None:
        lines += ["**No baseline pinned.** Run `accelerator eval pin` on the production model before gating.", ""]
    else:
        stale = b["suite_hash"] != suite.hash
        lines += [*_kv_table({"model": b["model"], "score": b["score"], "pass_rate": b["pass_rate"],
                              "judge_model": b["judge_model"], "pinned_at": b["pinned_at"], "suite_hash": b["suite_hash"]}), "",
                  "**Stale:** the dataset, rubric or judge changed since pinning; re-pin before gating." if stale
                  else f"Current suite hash `{suite.hash}` matches: scores are comparable.", ""]
    lines += ["The gate passes a candidate model only if the baseline exists and is current, the candidate scores at least "
              "`baseline - gate.tolerance`, and the optional pass-rate and regression limits hold.", "",
              *_audit_section(raw, [f"`{raw['dataset']}` and `{raw['rubric']}`",
                                    "everything the target agent touches during the run (its records share the eval's run_id)",
                                    f"`{raw['baseline']}` (written by pin, read by gate)"])]
    return "\n".join(lines)


def card_for(kind: str, path: str | Path) -> str:
    return {"agent": agent_card, "mcp-server": mcp_card, "eval-suite": eval_card}[kind](path)
