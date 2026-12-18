"""Agent Template configuration: every domain-specific value lives here, not in the loop."""

from accelerator.audit import audit_settings
from accelerator.config import ConfigSpec, Setting

DEFAULT_MODEL = "claude-opus-5-5"

# Models that accept the server-side refusal fallback (`fallbacks` parameter).
FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1", "claude-sonnet-5-5"}

AGENT_SPEC = ConfigSpec(
    asset="agent",
    env_prefix="ACCEL_AGENT",
    env_example="MODEL=claude-sonnet-5-5",
    settings=[
        Setting("name", None, "Short identifier for the agent; used in logs, audit records and eval reports.", (str,), required=True),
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
        # -- per-customer scope -------------------------------------------------
        Setting("scope.allowed_tools", None, "Tools this deployment may use; null allows every configured tool. Others are hidden from the model and refused.", (list,)),
        Setting("scope.paths", {}, "Named paths handlers use via ctx.path('<name>'), e.g. {orders: ./data/orders.json}. Relative to the config file.", (dict,)),
        Setting("scope.params", {}, "Per-customer values handlers read via ctx.params, e.g. limits or region codes.", (dict,)),
        Setting(
            "credentials", {},
            "Secrets handlers need, by reference only: ${env:NAME}, ${env:NAME:-dev-default} or ${file:/run/secrets/x}. "
            "Literal values are rejected; resolved values are redacted from audit logs.",
            (dict,),
        ),
        # -- asset card (documentation) -----------------------------------------
        Setting("card.environment", [], "Environment assumptions: network access, services, permissions the agent needs to work.", (list,)),
        Setting("card.expected_inputs", "", "What users are expected to send the agent, and what is out of scope.", (str,)),
        Setting("card.failure_modes", [], "Domain failure modes and how the agent handles each (the loop's built-in ones are listed automatically).", (list,)),
        Setting("card.data_accessed", [], "Data sources the agent reads or writes, so reviewers know what the audit trail will show.", (list,)),
        Setting("card.eval_suite", None, "Path to the suite.yaml that defines 'working' for this agent (relative to the config file).", (str,)),
        # -- serving (`accelerator agent serve`) --------------------------------
        Setting("service.host", "127.0.0.1", "Interface the HTTP service binds to. The container image sets 0.0.0.0.", (str,)),
        Setting("service.port", 8080, "HTTP port.", (int,)),
        Setting(
            "service.auth_token", None,
            "Bearer token callers must send, by reference only (e.g. ${env:AGENT_SERVICE_TOKEN}). "
            "The service refuses to start without one unless service.allow_unauthenticated is true.",
            (str,),
        ),
        Setting("service.allow_unauthenticated", False, "Serve without a token. Only for local development.", (bool,)),
        Setting("service.max_input_chars", 20000, "Longest user input accepted; longer requests get HTTP 413.", (int,)),
        Setting("service.max_concurrency", 8, "Runs in flight per process; extra requests get HTTP 429 with Retry-After.", (int,)),
        *audit_settings(),
    ],
)
