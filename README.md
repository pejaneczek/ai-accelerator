# AI Accelerator

Package a working AI asset once, so other teams can install it by setting values instead of editing code.

The accelerator covers three asset types. Each one has a packaging rule, and the tooling enforces that rule:

| Asset type | What it bundles | What correct packaging requires | Where it lives |
|---|---|---|---|
| **Agent Template** | The system prompt, the tool schemas, and the loop structure from a working agent. | Domain-specific values move into configuration with documented defaults, so a new team sets values instead of editing the loop. | [`accelerator/agent/`](accelerator/agent), template in [`accelerator/templates/agent/`](accelerator/templates/agent) |
| **MCP Server Package** | The tools the server exposes, their inputs, and the scope the installing team controls. | Every tool input is documented and the installing team sets the scope, so the server installs into a new environment without code edits. | [`accelerator/mcp/`](accelerator/mcp), template in [`accelerator/templates/mcp_server/`](accelerator/templates/mcp_server) |
| **Eval Suite** | The graded test set and the judge rubric that prove the asset works. | The dataset and rubric ship together, so a new team can run them in its own context. The same suite is the **deployment gate**: before a new model version goes to production, it runs against a pinned baseline score. | [`accelerator/evals/`](accelerator/evals), template in [`accelerator/templates/eval_suite/`](accelerator/templates/eval_suite) |

## Quick start

```bash
git clone <this repo> && cd ai-accelerator
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest                     # offline, no API key needed

ant auth login             # or set ANTHROPIC_API_KEY, for commands that call Claude
```

Scaffold, configure, check:

```bash
accelerator new agent        my-agent
accelerator new eval-suite   my-agent-evals      # targets ../my-agent/agent.yaml
accelerator new mcp-server   my-docs

accelerator validate my-agent                   # is it packaged correctly?
accelerator card my-agent                       # write ASSET.md: parameters, docs, audit bundle
accelerator config-docs agent                   # every setting, its default, what it does
```

Step-by-step setup for a fictional company: [`examples/README.md`](examples/README.md).

Worked examples: [`examples/support-agent`](examples/support-agent) (an agent),
[`examples/support-agent-evals`](examples/support-agent-evals) (its eval suite) and
[`examples/docs-mcp`](examples/docs-mcp) (an MCP server).

## How configuration works

Every asset reads one YAML file (`agent.yaml`, `server.yaml` or `suite.yaml`). Each setting has a default and a
one-line description, and the full reference is in [`docs/CONFIG.md`](docs/CONFIG.md), generated from the code
with `accelerator config-docs`. Values resolve in this order, later winning:

1. the default declared in the asset's spec
2. the YAML file
3. environment variables: `ACCEL_AGENT__MODEL=claude-sonnet-5-5`, `ACCEL_MCP__SCOPE__ROOTS='{"docs":"/srv/docs"}'`, `ACCEL_EVAL__GATE__TOLERANCE=0.05`

Unknown keys are rejected with the list of valid ones, so a typo can't silently fall back to a default.

## Parameterize, document, audit

Every asset meets the same three requirements. Each one is enforced in code and shows up in the asset's generated
`ASSET.md` (`accelerator card <asset>`).

| | Agent template | MCP server | Eval suite |
|---|---|---|---|
| **Parameterized** | prompts (`system_prompt`), paths (`scope.paths`), scope (`scope.allowed_tools`, `scope.params`), credentials by reference (`credentials`), thresholds (`max_turns`, `effort`, …) | scope (`scope.*`), per-customer paths (`scope.roots`), credentials by reference (`credentials`, for plugin tools) | thresholds (`case_pass_threshold`, `gate.*`), dataset and rubric paths |
| **Documented** (`ASSET.md`) | environment assumptions, expected inputs, failure modes (the loop's own plus declared ones), the eval that defines working, with its baseline | expected inputs per tool (from the live schemas), scope boundaries in effect, failure modes | rubric logic, what the scores mean, thresholds, the pinned baseline and whether it's current |
| **Audit bundle** | identity, data touched per tool call, action log per run | identity, paths touched per call, action log | identity, dataset cases touched, the agent's own records under the same `run_id`, plus pin and gate decisions |

**Credentials by reference.** Config never holds secrets, only `${env:NAME}`, `${env:NAME:-dev-default}` or
`${file:/run/secrets/name}`. A literal value under `credentials` is rejected. Resolved values are redacted from
audit logs, and cards show only the reference.

**Audit log.** JSON lines at `audit.path`, one record per action:

```json
{"ts": "...", "run_id": "3f9c1a2b7d4e", "asset": "agent", "asset_name": "order-support",
 "identity": {"principal": "svc-order-support", "source": "config", "on_behalf_of": "customer-42"},
 "action": "agent.tool_call", "outcome": "ok", "data_touched": ["orders.json#NW-10001"],
 "detail": {"tool": "lookup_order", "input": {"order_id": "NW-10001"}, "output": "..."}}
```

`audit.identity` names the service account the asset acts as. Without it, records name the OS user and host.
`--on-behalf-of` (on `agent run` and `eval run`) records the end user or ticket. Agent tool handlers record the
data they touch with `context.touch(...)`. MCP tools and eval runs record theirs automatically.

`validate` fails if a required card field is empty: `environment`, `expected_inputs` and `eval_suite` for agents,
`environment` for MCP servers. It warns when audit is off or no identity is set.

## Agent Template

```yaml
# agent.yaml
name: order-support
effort: medium
system_prompt:
  template: prompts/system.md          # wording, with {{placeholders}}
  variables:                           # the domain values
    shop_name: Northwind Outfitters
    refund_window_days: 30
tools:
  - name: lookup_order
    description: Look up one order by its ID.
    input_schema: {type: object, properties: {order_id: {type: string}}, required: [order_id], additionalProperties: false}
    handler: tools.py:lookup_order     # or an importable "package.module:function"
    strict: true
```

```bash
accelerator agent run examples/support-agent/agent.yaml "Where is order NW-10001?"
```

The loop ([`loop.py`](accelerator/agent/loop.py)) is a Messages API tool-use loop on `claude-opus-5-5` by
default, with adaptive thinking. It:

- validates each tool input against its schema before running the handler
- sends parallel tool results back in a single message
- returns tool failures to the model as `is_error` results instead of crashing
- handles `pause_turn`, `refusal` and `max_tokens`, and stops at `max_turns`
- sends the server-side refusal fallback (`fallbacks: default`) for models that support it. Set `fallbacks: null` to turn it off.

Handlers that declare a `context` parameter receive the deployment's scope and credentials
(`context.path("orders")`, `context.params`, `context.credential("refund_api_token")`) and record the data they
touch (`context.touch("orders.json#NW-10001")`). Tools outside `scope.allowed_tools` are hidden from the model,
and a call to one is refused and audited as `denied`.

`validate` fails if a template placeholder has no value, a handler can't be imported, or a schema is invalid.

## MCP Server Package

```yaml
# server.yaml: the installing team owns `scope`
name: team-docs
scope:
  roots:
    handbook: ./data                   # tools see paths like "handbook/runbooks/deploy.md"
  allow_write: false                   # write_document is only exposed when this is true
  allowed_extensions: [".md"]
  max_file_bytes: 200000
  max_results: 25
```

```bash
accelerator mcp serve examples/docs-mcp/server.yaml
accelerator mcp docs  examples/docs-mcp/server.yaml --out TOOLS.md

# install into Claude Code
claude mcp add team-docs -- accelerator mcp serve /abs/path/to/server.yaml
```

Tools: `list_documents`, `read_document`, `search_documents`, and `write_document` (opt-in). Teams add their own
tools with plugins (`tools.plugins: [plugins.py:register]`). A plugin receives the scope, the resolved credentials
and the audit log ([example](examples/docs-mcp/plugins.py)). Every input carries a
description, so the generated schema is the documentation ([example](examples/docs-mcp/TOOLS.md)). `validate`
fails if any input is undocumented. Every path is checked against the scope roots, including `..` and symlink
escapes. Refusals come back to the client as readable `is_error` results.

## Eval Suite and deployment gate

```
my-agent-evals/
  suite.yaml       # target agent, judge model, thresholds, gate settings
  dataset.jsonl    # {"id", "input", "reference"?, "checks"?, "tags"?} per line
  rubric.yaml      # weighted criteria, each scored 0-4 by the judge
  baseline.json    # pinned production score (commit it)
```

Each case is scored in two steps:

1. **Deterministic checks** (`must_contain`, `must_not_contain`, `tools_called`, `tools_not_called`). Any failure scores the case 0.
2. **LLM judge** (structured output). Scores each rubric criterion 0-4, which is normalized and weighted to a 0-1 case score.

```bash
accelerator eval run  examples/support-agent-evals/suite.yaml                 # score the current model
accelerator eval pin  examples/support-agent-evals/suite.yaml                 # pin it as the baseline
accelerator eval gate examples/support-agent-evals/suite.yaml --model <new>   # exit 1 if <new> regresses
```

The gate fails when:

- no baseline has been pinned
- the dataset, rubric, judge model or judge prompt changed since pinning (the suite hash doesn't match, so the scores aren't comparable)
- the candidate scores below `baseline - gate.tolerance`
- optional: the pass rate falls below `gate.min_pass_rate`, or more than `gate.max_regressed_cases` cases regress

[`.github/workflows/promote-model.yml`](.github/workflows/promote-model.yml) runs the gate by hand. If it passes, it opens a
pull request that switches production to the candidate and re-pins the baseline. See [Deployment](#deployment).

> The example suite ships **without** a `baseline.json`. Pin one with your own credentials before you use the gate.

## Deployment

Assets run as containers from one runtime image ([`Dockerfile`](Dockerfile)):

```bash
accelerator agent serve examples/support-agent/agent.yaml     # HTTP: /healthz, /readyz, POST /v1/run
accelerator mcp serve   examples/docs-mcp/server.yaml         # stdio, or HTTP /mcp with transport: streamable-http
docker compose -f deploy/compose.yaml up --build               # both, as containers
```

- **Auth:** both HTTP services require a bearer token (`service.auth_token` / `http.auth_token`, by reference) and
  refuse to start without one.
- **Configuration:** each environment's settings live in [`deploy/env/`](deploy/env), and secrets are injected by
  the platform.
- **Audit:** records go to stdout in containers, for the log collector.
- **Kubernetes:** manifests are in [`deploy/kubernetes/`](deploy/kubernetes). Each team ships its asset in its own
  image built from [`deploy/Dockerfile.asset`](deploy/Dockerfile.asset).
- **Model changes:** go through `promote-model.yml`, which runs the gate and then opens a PR. Merging the PR deploys
  the change.

Full guide: [`deploy/README.md`](deploy/README.md).

## Repository layout

```
accelerator/
  config.py          shared spec / defaults / env-override layer
  agent/             Agent Template: spec, prompt rendering, tool registry, loop
  mcp/               MCP Server Package: spec, scope enforcement, server
  evals/             Eval Suite: dataset+rubric loading, judge, runner, gate
  credentials.py     ${env:...}/${file:...} references and redaction
  audit.py           shared JSONL audit trail
  card.py            ASSET.md generation
  agent/service.py   HTTP service for agents (`agent serve`)
  mcp/http.py        remote MCP over HTTP with bearer auth (`mcp serve`)
  validate.py        packaging checks behind `accelerator validate`
  templates/         what `accelerator new` copies
examples/            one worked example per asset type, plus a step-by-step setup guide
deploy/              compose, Kubernetes, per-environment settings, team image Dockerfile
docs/CONFIG.md       generated settings reference
tests/               offline tests (fake Anthropic client)
```

## Cost note

`agent run`, `eval run`, `eval pin` and `eval gate` call the Claude API and are billed to your account. A
suite run costs about (cases × agent turns) plus one judge call per case. The tests and `validate` make no
API calls.

## License

MIT. See [LICENSE](LICENSE).
