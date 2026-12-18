"""The agent loop. Teams configure it; they do not edit it.

A manual Messages API tool-use loop:
  call model -> run every requested tool -> return all results in one user
  message -> repeat until the model ends its turn, refuses, runs out of
  tokens, or the max_turns cap is hit.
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
from accelerator.agent.tools import Tool, build_tools
from accelerator.config import load_config, resolve_path

log = logging.getLogger("accelerator.agent")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
TERMINAL_STOP_REASONS = {"end_turn", "stop_sequence", "max_tokens", "refusal"}


@dataclass
class ToolCall:
    name: str
    input: dict[str, Any]
    output: str
    is_error: bool


@dataclass
class AgentResult:
    text: str
    stop_reason: str
    turns: int
    model: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


class Agent:
    """Build from a resolved config dict (see ``Agent.from_file``)."""

    def __init__(self, config: Mapping[str, Any], client: Any | None = None, model: str | None = None):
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
        self.tools: dict[str, Tool] = build_tools(config["tools"], config.get("_base_dir", "."))

    @classmethod
    def from_file(cls, path: str | Path, client: Any | None = None, model: str | None = None) -> "Agent":
        return cls(load_config(AGENT_SPEC, path), client=client, model=model)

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

    def _run_tool(self, block: Any) -> tuple[dict[str, Any], ToolCall]:
        tool = self.tools.get(block.name)
        tool_input = dict(block.input or {})
        if tool is None:
            output, is_error = f"Error: unknown tool '{block.name}'.", True
        else:
            try:
                tool.validate(tool_input)
                output, is_error = tool.call(tool_input), False
            except jsonschema.ValidationError as e:
                output, is_error = f"Error: invalid input for {block.name}: {e.message}", True
            except Exception as e:  # tool failures go back to the model, not up the stack
                log.warning("tool %s failed: %s", block.name, e)
                output, is_error = f"Error: {type(e).__name__}: {e}", True
        result = {"type": "tool_result", "tool_use_id": block.id, "content": output}
        if is_error:
            result["is_error"] = True
        return result, ToolCall(block.name, tool_input, output, is_error)

    def run(self, user_input: str | list[dict[str, Any]]) -> AgentResult:
        messages: list[dict[str, Any]] = [{"role": "user", "content": user_input}]
        calls: list[ToolCall] = []
        usage = {"input_tokens": 0, "output_tokens": 0}
        response = None
        turns = 0
        stop_reason = "max_turns"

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
                result, call = self._run_tool(block)
                results.append(result)
                calls.append(call)
            messages.append({"role": "user", "content": results})  # all results in ONE message
        else:
            stop_reason = "max_turns"

        text = ""
        if response is not None:
            text = "".join(getattr(b, "text", "") for b in response.content if getattr(b, "type", None) == "text")
        return AgentResult(
            text=text, stop_reason=stop_reason, turns=turns, model=self.model,
            tool_calls=calls, messages=messages, usage=usage,
        )
