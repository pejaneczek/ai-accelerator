"""Tool registry: binds the JSON-schema tool definitions in config to Python handlers."""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

import jsonschema

from accelerator.config import ConfigError


@dataclass
class ToolContext:
    """Passed to handlers that declare a ``context`` parameter.

    Gives handlers the deployment's scope and credentials without reading
    config or environment themselves, and collects the data they touch for
    the audit trail.
    """

    paths: dict[str, Path] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    credentials: dict[str, str] = field(default_factory=dict)
    identity: dict[str, Any] = field(default_factory=dict)
    touched: list[str] = field(default_factory=list)

    def path(self, name: str) -> Path:
        if name not in self.paths:
            raise KeyError(f"scope.paths has no entry '{name}' (configured: {sorted(self.paths)})")
        return self.paths[name]

    def credential(self, name: str) -> str:
        if name not in self.credentials:
            raise KeyError(f"credentials has no entry '{name}' (configured: {sorted(self.credentials)})")
        return self.credentials[name]

    def touch(self, *refs: str) -> None:
        """Record data this call read or wrote, e.g. ctx.touch('orders.json#NW-10001')."""
        self.touched.extend(refs)


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., Any]
    strict: bool = False
    wants_context: bool = False

    def definition(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "description": self.description, "input_schema": self.input_schema}
        if self.strict:
            d["strict"] = True
        return d

    def validate(self, tool_input: Mapping[str, Any]) -> None:
        jsonschema.validate(dict(tool_input), self.input_schema)

    def call(self, tool_input: Mapping[str, Any], context: ToolContext | None = None) -> str:
        kwargs = dict(tool_input)
        if self.wants_context:
            kwargs["context"] = context or ToolContext()
        result = self.handler(**kwargs)
        return result if isinstance(result, str) else json.dumps(result, default=str)


def load_handler(ref: str, base_dir: str | Path) -> Callable[..., Any]:
    """Resolve 'package.module:func' or 'relative/file.py:func'."""
    if ":" not in ref:
        raise ConfigError(f"tool handler '{ref}' must look like 'module:function' or 'file.py:function'")
    target, func_name = ref.rsplit(":", 1)
    if target.endswith(".py"):
        path = (Path(base_dir) / target).resolve()
        if not path.is_file():
            raise ConfigError(f"tool handler file not found: {path}")
        mod_name = f"_accel_tools_{abs(hash(str(path)))}"
        module = sys.modules.get(mod_name)
        if module is None:
            spec = importlib.util.spec_from_file_location(mod_name, path)
            assert spec and spec.loader
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)
    else:
        module = importlib.import_module(target)
    func = getattr(module, func_name, None)
    if not callable(func):
        raise ConfigError(f"tool handler '{ref}': '{func_name}' is not a callable in {target}")
    return func


def build_tools(tool_specs: list[Mapping[str, Any]], base_dir: str | Path) -> dict[str, Tool]:
    tools: dict[str, Tool] = {}
    for i, spec in enumerate(tool_specs):
        for key in ("name", "description", "input_schema", "handler"):
            if key not in spec:
                raise ConfigError(f"tools[{i}] is missing '{key}'")
        unknown = set(spec) - {"name", "description", "input_schema", "handler", "strict"}
        if unknown:
            raise ConfigError(f"tools[{i}] ({spec['name']}): unknown keys {sorted(unknown)}")
        try:
            jsonschema.Draft202012Validator.check_schema(spec["input_schema"])
        except jsonschema.SchemaError as e:
            raise ConfigError(f"tools[{i}] ({spec['name']}): invalid input_schema: {e.message}") from e
        if spec["name"] in tools:
            raise ConfigError(f"duplicate tool name '{spec['name']}'")
        if spec.get("strict") and spec["input_schema"].get("additionalProperties") is not False:
            raise ConfigError(f"tools[{i}] ({spec['name']}): strict tools need additionalProperties: false")
        handler = load_handler(spec["handler"], base_dir)
        wants_context = "context" in inspect.signature(handler).parameters
        if wants_context and "context" in spec["input_schema"].get("properties", {}):
            raise ConfigError(f"tools[{i}] ({spec['name']}): 'context' is reserved for the ToolContext; rename the input")
        tools[spec["name"]] = Tool(
            name=spec["name"],
            description=spec["description"],
            input_schema=spec["input_schema"],
            handler=handler,
            strict=bool(spec.get("strict", False)),
            wants_context=wants_context,
        )
    return tools
