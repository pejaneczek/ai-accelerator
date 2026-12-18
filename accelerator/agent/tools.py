"""Tool registry: binds the JSON-schema tool definitions in config to Python handlers."""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

import jsonschema

from accelerator.config import ConfigError


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., Any]
    strict: bool = False

    def definition(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "description": self.description, "input_schema": self.input_schema}
        if self.strict:
            d["strict"] = True
        return d

    def validate(self, tool_input: Mapping[str, Any]) -> None:
        jsonschema.validate(dict(tool_input), self.input_schema)

    def call(self, tool_input: Mapping[str, Any]) -> str:
        result = self.handler(**tool_input)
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
        tools[spec["name"]] = Tool(
            name=spec["name"],
            description=spec["description"],
            input_schema=spec["input_schema"],
            handler=load_handler(spec["handler"], base_dir),
            strict=bool(spec.get("strict", False)),
        )
    return tools
