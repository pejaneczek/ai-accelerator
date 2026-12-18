"""Packaging checks: does this asset install into a new environment without code edits?"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from accelerator.config import ConfigError, load_config, resolve_path

ASSET_FILES = {"agent.yaml": "agent", "server.yaml": "mcp-server", "suite.yaml": "eval-suite"}


@dataclass
class Finding:
    level: str  # "error" | "warning" | "ok"
    message: str


def detect(path: Path) -> list[tuple[str, Path]]:
    if path.is_file():
        kind = ASSET_FILES.get(path.name)
        return [(kind, path)] if kind else []
    return [(kind, path / f) for f, kind in ASSET_FILES.items() if (path / f).is_file()]


def validate_agent(path: Path) -> list[Finding]:
    from accelerator.agent.prompt import placeholders
    from accelerator.agent.spec import AGENT_SPEC, FALLBACK_MODELS
    from accelerator.agent.tools import build_tools

    out: list[Finding] = []
    cfg = load_config(AGENT_SPEC, path)
    tpl = resolve_path(cfg, cfg["system_prompt"]["template"])
    if not tpl.is_file():
        return [Finding("error", f"system prompt template not found: {tpl}")]
    missing = placeholders(tpl.read_text(encoding="utf-8")) - set(cfg["system_prompt"]["variables"])
    if missing:
        out.append(Finding("error", f"placeholders without values: {sorted(missing)} (set system_prompt.variables)"))
    unused = set(cfg["system_prompt"]["variables"]) - placeholders(tpl.read_text(encoding="utf-8"))
    if unused:
        out.append(Finding("warning", f"variables not used by the template: {sorted(unused)}"))
    tools = build_tools(cfg["tools"], cfg["_base_dir"])
    if cfg["fallbacks"] and cfg["model"] not in FALLBACK_MODELS:
        out.append(Finding("warning", f"model {cfg['model']} has no server-side fallback; 'fallbacks' will not be sent"))
    out.append(Finding("ok", f"agent '{cfg['name']}' on {cfg['model']} with {len(tools)} tool(s)"))
    return out


def validate_mcp(path: Path) -> list[Finding]:
    from accelerator.mcp.server import load_server, undocumented_inputs

    server = load_server(path)
    missing = undocumented_inputs(server)
    out = [Finding("error", f"tool inputs without descriptions: {missing}")] if missing else []
    out.append(Finding("ok", f"MCP server '{server.name}' builds from config"))
    return out


def validate_eval(path: Path) -> list[Finding]:
    from accelerator.evals.gate import load_baseline
    from accelerator.evals.suite import load_suite

    suite = load_suite(path)
    out: list[Finding] = []
    if not suite.agent_config_path.is_file():
        out.append(Finding("error", f"target agent config not found: {suite.agent_config_path}"))
    baseline = load_baseline(suite)
    if baseline is None:
        out.append(Finding("warning", "no pinned baseline yet: run `accelerator eval pin` before using the gate"))
    elif baseline["suite_hash"] != suite.hash:
        out.append(Finding("error", "pinned baseline is stale (dataset, rubric or judge changed); re-pin it"))
    out.append(Finding("ok", f"suite '{suite.name}': {len(suite.cases)} cases, {len(suite.criteria)} rubric criteria, hash {suite.hash}"))
    return out


VALIDATORS = {"agent": validate_agent, "mcp-server": validate_mcp, "eval-suite": validate_eval}


def validate(path: str | Path) -> list[tuple[str, Path, list[Finding]]]:
    path = Path(path)
    assets = detect(path)
    if not assets:
        raise ConfigError(f"no asset found at {path} (expected one of {sorted(ASSET_FILES)})")
    results = []
    for kind, file in assets:
        try:
            findings = VALIDATORS[kind](file)
        except (ConfigError, ValueError, OSError, ImportError) as e:
            findings = [Finding("error", str(e))]
        results.append((kind, file, findings))
    return results
