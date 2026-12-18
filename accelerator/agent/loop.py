"""The agent loop. Teams configure it; they do not edit it.

A manual Messages API tool-use loop:
  call model -> run every requested tool -> return all results in one user
  message -> repeat until the model ends its turn, refuses, runs out of
  tokens, or the max_turns cap is hit.

Every run writes an audit trail: who it ran as, each tool call with the data
it touched, and how the run ended.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import anthropic
import jsonschema

from accelerator.agent.prompt import render
from accelerator.agent.spec import AGENT_SPEC, FALLBACK_MODELS
from accelerator.agent.tools import Tool, ToolContext, build_tools
from accelerator.audit import AuditLog
from accelerator.config import ConfigError, load_config, resolve_path

log = logging.getLogger("accelerator.agent")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
TERMINAL_STOP_REASONS = {"end_turn", "stop_sequence", "max_tokens", "refusal"}

# Listed in every agent's asset card. Keep in step with the code below.
HANDLED_FAILURES = [
    "Tool raises an exception: the error is returned to the model as an is_error tool result; the run continues.",
    "Tool input fails its JSON schema: the handler is not called; the validation error goes back to the model.",
    "Model calls a tool that is unknown or outside scope.allowed_tools: refused with an is_error result, audited as 'denied'.",
    "Model refuses (stop_reason 'refusal'): the run stops; with fallbacks enabled the API first retries on the fallback model.",
    "Output hits max_tokens: the run stops with stop_reason 'max_tokens'.",
    "Server tool pauses (stop_reason 'pause_turn'): the loop re-sends to continue.",
    "Runaway loop: stops after max_turns model calls with stop_reason 'max_turns'.",
    "API errors (rate limit, overload, network): retried by the SDK, then raised to the caller and audited as an error.",
]


@dataclass
class ToolCall:
    name: str
    input: dict[str, Any]
    output: str
    is_error: bool
    data_touched: list[str] = field(default_factory=list)


@dataclass
class AgentResult:
    text: str
    stop_reason: str
    turns: int
    model: str
    run_id: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


class Agent:
    """Build from a resolved config dict (see ``Agent.from_file``)."""

    def __init__(self, config: Mapping[str, Any], client: Any | None = None, model: str | None = None,
                 audit: AuditLog | None = None):
        self.config = dict(config)
        self.name: str = config["name"]
        self.model: str = model or config["model"]
        self.client = client or anthropic.Anthropic()
        template_path = resolve_path(config, config["system_prompt"]["template"])
        self.system_prompt = render(
            Path(template_path).read_text(encoding="utf-8"),
            config["system_prompt"]["variables"],
            source=str(template_path),
        )
        all_tools = build_tools(config["tools"], config.get("_base_dir", "."))
        allowed = config["scope"]["allowed_tools"]
        if allowed is not None:
            unknown = set(allowed) - set(all_tools)
            if unknown:
                raise ConfigError(f"scope.allowed_tools names tools that are not configured: {sorted(unknown)}")
        self.tools: dict[str, Tool] = {n: t for n, t in all_tools.items() if allowed is None or n in allowed}
        self.scope_paths = {k: resolve_path(config, v) for k, v in config["scope"]["paths"].items()}
        self.audit = audit or AuditLog.from_config(config, asset="agent")

    @classmethod
    def from_file(cls, path: str | Path, client: Any | None = None, model: str | None = None,
                  audit: AuditLog | None = None) -> "Agent":
        return cls(load_config(AGENT_SPEC, path), client=client, model=model, audit=audit)

    # ------------------------------------------------------------------
    def _request_kwargs(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.config["max_tokens"],
            "system": self.system_prompt,
            "messages": messages,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.config["effort"]},
        }
        if self.tools:
            kwargs["tools"] = [t.definition() for t in self.tools.values()]
        fallbacks = self.config.get("fallbacks")
        if fallbacks and self.model in FALLBACK_MODELS:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = fallbacks
        return kwargs

    def _context(self, audit: AuditLog) -> ToolContext:
        return ToolContext(
            paths=dict(self.scope_paths),
            params=dict(self.config["scope"]["params"]),
            credentials=dict(self.config["credentials"]),
            identity=dict(audit.identity),
        )

    def _run_tool(self, block: Any, audit: AuditLog) -> tuple[dict[str, Any], ToolCall]:
        tool = self.tools.get(block.name)
        tool_input = dict(block.input or {})
        ctx = self._context(audit)
        outcome = "ok"
        if tool is None:
            output, is_error, outcome = f"Error: tool '{block.name}' is not available in this deployment.", True, "denied"
        else:
            try:
                tool.validate(tool_input)
                output, is_error = tool.call(tool_input, ctx), False
            except jsonschema.ValidationError as e:
                output, is_error, outcome = f"Error: invalid input for {block.name}: {e.message}", True, "invalid_input"
            except Exception as e:  # tool failures go back to the model, not up the stack
                log.warning("tool %s failed: %s", block.name, e)
                output, is_error, outcome = f"Error: {type(e).__name__}: {e}", True, "error"
        audit.record("agent.tool_call", data=ctx.touched, outcome=outcome,
                     detail={"tool": block.name, "input": tool_input, "output": output})
        result = {"type": "tool_result", "tool_use_id": block.id, "content": output}
        if is_error:
            result["is_error"] = True
        return result, ToolCall(block.name, tool_input, output, is_error, list(ctx.touched))

    def run(self, user_input: str | list[dict[str, Any]], on_behalf_of: str | None = None,
            run_id: str | None = None) -> AgentResult:
        audit = self.audit.with_run(run_id, on_behalf_of)  # new run_id unless the caller shares one (evals do)
        messages: list[dict[str, Any]] = [{"role": "user", "content": user_input}]
        calls: list[ToolCall] = []
        usage = {"input_tokens": 0, "output_tokens": 0}
        response = None
        turns = 0
        stop_reason = "max_turns"
        audit.record("agent.run_start", detail={"model": self.model, "input": user_input,
                                                 "tools": sorted(self.tools)})
        try:
            while turns < self.config["max_turns"]:
                turns += 1
                response = self.client.beta.messages.create(**self._request_kwargs(messages))
                for k in usage:
                    usage[k] += getattr(getattr(response, "usage", None), k, 0) or 0
                messages.append({"role": "assistant", "content": response.content})
                stop_reason = response.stop_reason

                if stop_reason in TERMINAL_STOP_REASONS:
                    break
                if stop_reason == "pause_turn":
                    continue
                tool_blocks = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
                if not tool_blocks:
                    break
                results = []
                for block in tool_blocks:
                    result, call = self._run_tool(block, audit)
                    results.append(result)
                    calls.append(call)
                messages.append({"role": "user", "content": results})  # all results in ONE message
            else:
                stop_reason = "max_turns"
        except Exception as e:
            audit.record("agent.run_end", outcome="error", detail={"error": f"{type(e).__name__}: {e}", "turns": turns})
            raise

        text = ""
        if response is not None:
            text = "".join(getattr(b, "text", "") for b in response.content if getattr(b, "type", None) == "text")
        audit.record(
            "agent.run_end",
            outcome="ok" if stop_reason in ("end_turn", "stop_sequence") else stop_reason,
            data=[d for c in calls for d in c.data_touched],
            detail={"stop_reason": stop_reason, "turns": turns, "usage": usage, "output": text},
        )
        return AgentResult(
            text=text, stop_reason=stop_reason, turns=turns, model=self.model, run_id=audit.run_id,
            tool_calls=calls, messages=messages, usage=usage,
        )
