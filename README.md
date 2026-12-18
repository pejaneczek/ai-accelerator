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
accelerator config-docs agent                   # every setting, its default, what it does
```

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

Tools: `list_documents`, `read_document`, `search_documents`, and `write_document` (opt-in). Every input carries a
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

[`.github/workflows/model-gate.yml`](.github/workflows/model-gate.yml) runs the gate by hand (`workflow_dispatch`)
with an `ANTHROPIC_API_KEY` repository secret. After promoting a model, re-pin from the gate's report:
`accelerator eval pin <suite> --from-report gate-report.json`.

> The example suite ships **without** a `baseline.json`. Pin one with your own credentials before you use the gate.

## Repository layout

```
accelerator/
  config.py          shared spec / defaults / env-override layer
  agent/             Agent Template: spec, prompt rendering, tool registry, loop
  mcp/               MCP Server Package: spec, scope enforcement, server
  evals/             Eval Suite: dataset+rubric loading, judge, runner, gate
  validate.py        packaging checks behind `accelerator validate`
  templates/         what `accelerator new` copies
examples/            one worked example per asset type
docs/CONFIG.md       generated settings reference
tests/               offline tests (fake Anthropic client)
```

## Cost note

`agent run`, `eval run`, `eval pin` and `eval gate` call the Claude API and are billed to your account. A
suite run costs about (cases × agent turns) plus one judge call per case. The tests and `validate` make no
API calls.

## License

MIT. See [LICENSE](LICENSE).
