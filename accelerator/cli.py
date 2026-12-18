"""`accelerator` command line."""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
from datetime import datetime
from importlib.resources import files
from pathlib import Path

from accelerator.config import ConfigError

TEMPLATES = {"agent": "agent", "mcp-server": "mcp_server", "eval-suite": "eval_suite"}


def _spec(kind: str):
    if kind == "agent":
        from accelerator.agent.spec import AGENT_SPEC
        return AGENT_SPEC
    if kind == "mcp-server":
        from accelerator.mcp.spec import MCP_SPEC
        return MCP_SPEC
    from accelerator.evals.spec import EVAL_SPEC
    return EVAL_SPEC


def cmd_new(a: argparse.Namespace) -> int:
    dest = Path(a.directory)
    if dest.exists() and any(dest.iterdir()):
        print(f"error: {dest} exists and is not empty", file=sys.stderr)
        return 1
    src = files("accelerator") / "templates" / TEMPLATES[a.kind]
    shutil.copytree(str(src), dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    print(f"Created {a.kind} in {dest}. Next: edit the YAML, then `accelerator validate {dest}`.")
    return 0


def cmd_validate(a: argparse.Namespace) -> int:
    from accelerator.validate import validate

    ok = True
    for kind, file, findings in validate(a.path):
        print(f"{kind}: {file}")
        for f in findings:
            mark = {"ok": "  ok ", "warning": "  warn", "error": "  FAIL"}[f.level]
            print(f"{mark}  {f.message}")
            ok &= f.level != "error"
    return 0 if ok else 1


def cmd_config_docs(a: argparse.Namespace) -> int:
    print(_spec(a.kind).describe_markdown())
    return 0


def cmd_card(a: argparse.Namespace) -> int:
    from accelerator.card import card_for
    from accelerator.validate import detect

    assets = detect(Path(a.path))
    if not assets:
        print(f"error: no asset found at {a.path}", file=sys.stderr)
        return 1
    for kind, file in assets:
        md = card_for(kind, file)
        if a.stdout:
            print(md)
        else:
            out = file.parent / "ASSET.md"
            out.write_text(md + "\n", encoding="utf-8")
            print(f"wrote {out}")
    return 0


def cmd_agent_run(a: argparse.Namespace) -> int:
    from accelerator.agent import Agent

    agent = Agent.from_file(a.config, model=a.model)
    result = agent.run(a.input, on_behalf_of=a.on_behalf_of)
    if a.json:
        print(json.dumps({"text": result.text, "stop_reason": result.stop_reason, "turns": result.turns, "run_id": result.run_id,
                          "tool_calls": [c.__dict__ for c in result.tool_calls], "usage": result.usage}, indent=2))
    else:
        print(result.text)
        print(f"\n[{result.stop_reason} after {result.turns} turn(s), {len(result.tool_calls)} tool call(s); "
              f"run {result.run_id}, audit: {agent.audit.destination or 'disabled'}]", file=sys.stderr)
    return 0


def cmd_mcp_serve(a: argparse.Namespace) -> int:
    from accelerator.config import load_config
    from accelerator.mcp.server import build_server
    from accelerator.mcp.spec import MCP_SPEC

    cfg = load_config(MCP_SPEC, a.config)
    if cfg["transport"] == "streamable-http":
        from accelerator.mcp.http import serve_http

        serve_http(cfg)
    else:
        if cfg["audit"]["sink"] == "stdout":
            raise ConfigError("audit.sink 'stdout' would corrupt the stdio protocol; use 'stderr' or 'file'")
        build_server(cfg).run("stdio")
    return 0


def cmd_agent_serve(a: argparse.Namespace) -> int:
    from accelerator.agent import Agent
    from accelerator.agent.service import serve

    serve(Agent.from_file(a.config, model=a.model))
    return 0


def cmd_mcp_docs(a: argparse.Namespace) -> int:
    from accelerator.mcp.server import load_server, tool_docs_markdown

    md = tool_docs_markdown(load_server(a.config))
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
        print(f"wrote {a.out}")
    else:
        print(md)
    return 0


def _default_report_path(suite, model: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path(suite.config["_base_dir"]) / "runs" / f"{stamp}-{model}.json"


def _print_report(report) -> None:
    print(f"{report.suite} on {report.model}: score {report.score:.3f}, pass rate {report.pass_rate:.0%} "
          f"({sum(c.passed for c in report.cases)}/{len(report.cases)})")
    for c in report.cases:
        status = "pass" if c.passed else "FAIL"
        extra = "; ".join(c.checks_failed + ([c.error] if c.error else []))
        print(f"  {status}  {c.id:<28} {c.score:.2f}  {extra}")


def cmd_eval_run(a: argparse.Namespace) -> int:
    from accelerator.evals import load_suite, run_suite

    suite = load_suite(a.suite)
    report = run_suite(suite, model=a.model, on_behalf_of=a.on_behalf_of)
    path = report.save(a.out or _default_report_path(suite, report.model))
    _print_report(report)
    print(f"report: {path}\naudit:  {report.audit_log or 'disabled'} (run {report.run_id})")
    return 0


def cmd_eval_pin(a: argparse.Namespace) -> int:
    from accelerator.evals import RunReport, load_suite, pin_baseline, run_suite

    suite = load_suite(a.suite)
    if a.from_report:
        report = RunReport.load(a.from_report)
    else:
        report = run_suite(suite, model=a.model)
        report.save(_default_report_path(suite, report.model))
        _print_report(report)
    baseline = pin_baseline(suite, report, note=a.note or "")
    print(f"pinned {baseline['model']} at {baseline['score']:.3f} -> {suite.baseline_path}")
    return 0


def cmd_eval_gate(a: argparse.Namespace) -> int:
    from accelerator.evals import RunReport, evaluate_gate, load_baseline, load_suite, run_suite

    if not (a.model or a.from_report):
        print("error: give --model (the candidate) or --from-report", file=sys.stderr)
        return 2
    suite = load_suite(a.suite)
    baseline = load_baseline(suite)
    if a.from_report:
        report = RunReport.load(a.from_report)
    else:
        report = run_suite(suite, model=a.model)
        report.save(a.out or _default_report_path(suite, report.model))
        _print_report(report)
    result = evaluate_gate(suite, report, baseline)
    print(result.summary())
    return 0 if result.passed else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="accelerator", description=__doc__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("new", help="scaffold a new asset from its template")
    s.add_argument("kind", choices=list(TEMPLATES))
    s.add_argument("directory")
    s.set_defaults(func=cmd_new)

    s = sub.add_parser("validate", help="check that an asset is packaged correctly")
    s.add_argument("path", help="asset directory or its agent.yaml / server.yaml / suite.yaml")
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("card", help="generate ASSET.md: parameters, docs and audit bundle for an asset")
    s.add_argument("path", help="asset directory or its config file")
    s.add_argument("--stdout", action="store_true", help="print instead of writing ASSET.md")
    s.set_defaults(func=cmd_card)

    s = sub.add_parser("config-docs", help="print every setting of an asset type with its default")
    s.add_argument("kind", choices=list(TEMPLATES))
    s.set_defaults(func=cmd_config_docs)

    agent = sub.add_parser("agent", help="Agent Template commands").add_subparsers(dest="sub", required=True)
    s = agent.add_parser("run", help="run the agent once")
    s.add_argument("config")
    s.add_argument("input")
    s.add_argument("--model", help="override the configured model")
    s.add_argument("--json", action="store_true")
    s.add_argument("--on-behalf-of", help="end user or ticket this run serves; recorded in the audit log")
    s.set_defaults(func=cmd_agent_run)

    s = agent.add_parser("serve", help="serve the agent over HTTP (/healthz, /readyz, POST /v1/run)")
    s.add_argument("config")
    s.add_argument("--model", help="override the configured model")
    s.set_defaults(func=cmd_agent_serve)

    mcp = sub.add_parser("mcp", help="MCP Server Package commands").add_subparsers(dest="sub", required=True)
    s = mcp.add_parser("serve", help="start the server (stdio, or HTTP when transport is streamable-http)")
    s.add_argument("config")
    s.set_defaults(func=cmd_mcp_serve)
    s = mcp.add_parser("docs", help="render tool input docs from the live schemas")
    s.add_argument("config")
    s.add_argument("--out")
    s.set_defaults(func=cmd_mcp_docs)

    ev = sub.add_parser("eval", help="Eval Suite commands").add_subparsers(dest="sub", required=True)
    s = ev.add_parser("run", help="run the suite and write a report")
    s.add_argument("suite")
    s.add_argument("--model", help="model to evaluate (defaults to the agent config's model)")
    s.add_argument("--out")
    s.add_argument("--on-behalf-of", help="who requested this run (e.g. a release ticket); recorded in the audit log")
    s.set_defaults(func=cmd_eval_run)
    s = ev.add_parser("pin", help="pin the baseline score the gate compares against")
    s.add_argument("suite")
    s.add_argument("--model")
    s.add_argument("--from-report", help="pin from an existing run report instead of re-running")
    s.add_argument("--note")
    s.set_defaults(func=cmd_eval_pin)
    s = ev.add_parser("gate", help="run a candidate model against the pinned baseline; exit 1 if it fails")
    s.add_argument("suite")
    s.add_argument("--model", help="candidate model version (required unless --from-report)")
    s.add_argument("--from-report")
    s.add_argument("--out")
    s.set_defaults(func=cmd_eval_gate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
