"""Agent Template configuration: every domain-specific value lives here, not in the loop."""

from accelerator.config import ConfigSpec, Setting

DEFAULT_MODEL = "claude-opus-5-5"

# Models that accept the server-side refusal fallback (`fallbacks` parameter).
FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1", "claude-sonnet-5-5"}

AGENT_SPEC = ConfigSpec(
    asset="agent",
    env_prefix="ACCEL_AGENT",
    env_example="MODEL=claude-sonnet-5-5",
    settings=[
        Setting("name", None, "Short identifier for the agent; used in logs and eval reports.", (str,), required=True),
        Setting("description", "", "One-line description of what the agent is for.", (str,)),
        Setting("model", DEFAULT_MODEL, "Claude model ID the loop calls. Change it here (or via the eval gate), never in code.", (str,)),
        Setting(
            "effort", "high",
            "Thinking depth / token spend (output_config.effort). Lower for simple routing agents.",
            (str,), choices=("low", "medium", "high", "xhigh", "max"),
        ),
        Setting("max_tokens", 16000, "Per-response output ceiling.", (int,)),
        Setting("max_turns", 20, "Safety cap on model calls per run; the loop stops with stop_reason 'max_turns'.", (int,)),
        Setting(
            "fallbacks", "default",
            "Server-side refusal fallback: 'default', a list like [{model: claude-opus-4-8}], or null to disable. "
            "Only sent for models that support it.",
            (str, list),
        ),
        Setting("system_prompt.template", "prompts/system.md", "Path (relative to the config file) of the system prompt template. Placeholders use {{name}}.", (str,)),
        Setting("system_prompt.variables", {}, "Values substituted into the template's {{placeholders}}. Every placeholder must be set.", (dict,)),
        Setting(
            "tools", [],
            "Tool definitions: name, description, input_schema (JSON Schema), handler ('module:function' or "
            "'file.py:function' relative to the config), optional strict (bool).",
            (list,),
        ),
    ],
)
