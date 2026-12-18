# Examples: setting up the accelerator at a company

The folders here are one finished asset of each type, set up the way a team would set up its own:

| Folder | Asset type | What it is |
|---|---|---|
| [`support-agent/`](support-agent) | Agent Template | An order-support agent: looks orders up and opens refunds |
| [`support-agent-evals/`](support-agent-evals) | Eval Suite | The dataset and rubric that prove that agent works, and the deployment gate |
| [`docs-mcp/`](docs-mcp) | MCP Server Package | Read-only access to a folder of team docs, plus one plugin tool |

The walkthrough below builds them step by step for **Northwind Outfitters**, a fictional online outdoor shop. In
each step you create or edit files yourself. The example folder shows the finished result to compare against.

Steps 1-5, 8 and 10 run offline. Steps 6, 7 and 9 call the Claude API and are billed to your account. Step 11
needs Docker; its `/v1/run` call is billed too.

---

## Step 0: Install

```bash
git clone https://github.com/pejaneczek/ai-accelerator.git && cd ai-accelerator
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q                      # offline; should pass before you start
```

For the steps that call Claude, sign in once with `ant auth login`, or set `ANTHROPIC_API_KEY`.

## Step 1: Scaffold the three assets

Northwind's support team creates one folder per asset from the packaged templates:

```bash
mkdir -p northwind && cd northwind
accelerator new agent      order-support
accelerator new eval-suite order-support-evals
accelerator new mcp-server team-docs
```

The templates use placeholder names (`my-agent`, `my-agent-evals`), so point the agent and its eval suite at each
other:

```yaml
# order-support/agent.yaml
card:
  eval_suite: ../order-support-evals/suite.yaml

# order-support-evals/suite.yaml
target:
  agent_config: ../order-support/agent.yaml
```

```bash
accelerator validate order-support
accelerator validate order-support-evals
accelerator validate team-docs
```

No `FAIL` lines should appear. Warnings such as "audit.identity is not set" are fine for now; step 4 fixes them.

`accelerator config-docs agent` lists every setting with its default. The same list is in
[`docs/CONFIG.md`](../docs/CONFIG.md).

## Step 2: Configure the agent with values, not code

Edit `order-support/agent.yaml`. Everything specific to Northwind goes here:

```yaml
name: order-support
effort: medium

system_prompt:
  template: prompts/system.md           # the wording, with {{placeholders}}
  variables:
    shop_name: Northwind Outfitters
    escalation_contact: support@example.com
```

Write the prompt in `order-support/prompts/system.md` with `{{shop_name}}` and `{{escalation_contact}}` as
placeholders. Finished version: [`support-agent/prompts/system.md`](support-agent/prompts/system.md).

## Step 3: Add tools, scope and credentials

Declare each tool's schema in `agent.yaml`, and write its handler in `tools.py`:

```yaml
tools:
  - name: lookup_order
    description: Look up one order by its ID (format NW-12345).
    input_schema:
      type: object
      properties:
        order_id: {type: string, description: "Order ID, e.g. NW-10001"}
      required: [order_id]
      additionalProperties: false
    handler: tools.py:lookup_order
    strict: true
  # create_refund_request: same pattern

scope:
  allowed_tools: [lookup_order, create_refund_request]   # drop one to switch it off for this deployment
  paths:
    orders: ./data/orders.json          # per-environment data location
  params:
    refund_window_days: 30              # business rule the tools enforce

credentials:
  refund_api_token: ${env:NW_REFUND_API_TOKEN:-demo-refund-token}   # a reference, never the secret itself
```

Handlers never read config or environment variables themselves. They get everything through `context`, and record
the data they touch for the audit log:

```python
def lookup_order(order_id: str, context) -> dict:
    context.touch(f"orders.json#{order_id}")                     # shows up in the audit log
    orders = json.loads(context.path("orders").read_text())      # from scope.paths
    window = context.params["refund_window_days"]                # from scope.params
    ...

def create_refund_request(order_id: str, reason: str, context) -> dict:
    token = context.credential("refund_api_token")               # resolved from the env var
    ...
```

Full handlers: [`support-agent/tools.py`](support-agent/tools.py). Sample data:
[`support-agent/data/orders.json`](support-agent/data/orders.json).

> A literal secret under `credentials` (e.g. `refund_api_token: sk-123`) is rejected when the config loads.

## Step 4: Document the asset and set its audit identity

Fill in the `card` and `audit` sections in `agent.yaml`. `validate` fails while `environment`,
`expected_inputs` or `eval_suite` is empty.

```yaml
card:
  environment:
    - Read access to the orders file at scope.paths.orders.
    - Network access to the refund API, authenticated with credentials.refund_api_token.
  expected_inputs: >
    A customer message about one order, usually with an order ID. Address changes and anything
    unrelated to orders are out of scope and go to the escalation contact.
  failure_modes:
    - Refund outside the window - create_refund_request refuses even if the model asks.
  data_accessed:
    - orders.json, one record per lookup
  eval_suite: ../order-support-evals/suite.yaml

audit:
  identity: svc-order-support           # the service account this agent acts as
```

Then check the package and generate the asset card:

```bash
accelerator validate order-support
accelerator card order-support          # writes order-support/ASSET.md
```

Compare with [`support-agent/ASSET.md`](support-agent/ASSET.md). It lists the environment, inputs, tools, scope,
credential *references*, failure modes, the eval suite and where the audit log goes.

## Step 5: Write the eval suite

In `order-support-evals/`, the dataset and the rubric ship together.

`dataset.jsonl` has one case per line. `checks` are hard pass/fail rules, and `reference` guides the judge:

```json
{"id": "refund-outside-window", "input": "Can I get a refund for NW-10003? The tent leaks.", "reference": "55 days old, outside the window; declines without opening a refund.", "checks": {"tools_called": ["lookup_order"], "tools_not_called": ["create_refund_request"]}}
```

`rubric.yaml` lists weighted criteria that the judge scores 0-4:

```yaml
criteria:
  - id: policy
    weight: 3
    description: Refunds only for delivered orders inside the window, with the request ID given when one is opened.
```

`suite.yaml` sets the thresholds and says what a score means for Northwind:

```yaml
name: order-support-evals
target: {agent_config: ../order-support/agent.yaml}
case_pass_threshold: 0.7
gate: {tolerance: 0.02, max_regressed_cases: 0}
card:
  score_meaning: >
    Share of conversations handled correctly. Below 0.8, expect wrong refund decisions.
audit: {identity: svc-order-support-evals}
```

Finished versions: [`support-agent-evals/`](support-agent-evals). Run `accelerator validate order-support-evals`.

## Step 6: Try the agent (calls Claude)

```bash
accelerator agent run order-support/agent.yaml "Where is my order NW-10001?" --on-behalf-of ticket-1042
```

The answer goes to stdout. The run ID and the audit log path go to stderr.

## Step 7: Run the evals and pin a baseline (calls Claude)

```bash
accelerator eval run order-support-evals/suite.yaml      # scores every case, writes a report to runs/
accelerator eval pin order-support-evals/suite.yaml --note "go-live baseline"
```

`pin` writes `baseline.json` with the model, score and suite hash. Commit it, because it's what the deployment gate
compares against.

## Step 8: Give staff the docs MCP server

In `team-docs/server.yaml`, the installing team sets the scope:

```yaml
name: team-docs
scope:
  roots:
    handbook: ./data                    # production: ACCEL_MCP__SCOPE__ROOTS='{"handbook": "/srv/handbook"}'
  allowed_extensions: [".md"]
  allow_write: false
card:
  environment:
    - The handbook directory is mounted read-only at scope.roots.handbook.
audit: {identity: svc-team-docs-mcp}
```

```bash
accelerator validate team-docs
accelerator mcp docs team-docs/server.yaml --out team-docs/TOOLS.md    # input docs from the live schemas
claude mcp add team-docs -- accelerator mcp serve "$PWD/team-docs/server.yaml"
```

Need a tool that calls another service? Add a plugin. See [`docs-mcp/plugins.py`](docs-mcp/plugins.py) and
`tools.plugins` / `credentials` in [`docs-mcp/server.yaml`](docs-mcp/server.yaml).

## Step 9: Gate a model change (calls Claude)

Before Northwind switches the agent to another model:

```bash
accelerator eval gate order-support-evals/suite.yaml --model claude-sonnet-5-5
```

- **Exit 0:** the candidate held the pinned baseline (within `gate.tolerance`, no more regressed cases than
  allowed). Promote it by setting `model:` in `agent.yaml` or `ACCEL_AGENT__MODEL`, then re-pin with
  `accelerator eval pin order-support-evals/suite.yaml --from-report <gate report>`.
- **Exit 1:** blocked. The output lists the reasons and the regressed cases.

If the dataset, rubric or judge changed after the baseline was pinned, the gate fails until someone re-pins on
purpose, because the old score isn't comparable.

In CI, use [`.github/workflows/promote-model.yml`](../.github/workflows/promote-model.yml). It runs the gate and, if
the gate passes, opens a pull request that switches production to the candidate and re-pins the baseline.

## Step 10: Review what happened

Every run appends to `audit/audit.jsonl` next to its config. Each record says who acted (and for whom), what data
was touched, and what happened, with secrets redacted:

```bash
# everything one agent run did
jq -c 'select(.run_id=="<run id>") | {action, outcome, data_touched}' order-support/audit/audit.jsonl

# every refund the agent opened, and for whom
jq -c 'select(.detail.tool=="create_refund_request" and .outcome=="ok")
       | {ts, for: .identity.on_behalf_of, data_touched}' order-support/audit/audit.jsonl
```

Audit logs are gitignored. In production, point `audit.path` at durable storage.

## Step 11: Deploy as containers

Give the agent a service token, then run both assets as containers:

```yaml
# order-support/agent.yaml
service:
  auth_token: ${env:AGENT_SERVICE_TOKEN}    # callers send it as a bearer token

# team-docs/server.yaml
http:
  auth_token: ${env:MCP_AUTH_TOKEN}
```

```bash
export ANTHROPIC_API_KEY=... AGENT_SERVICE_TOKEN=$(openssl rand -hex 24) MCP_AUTH_TOKEN=$(openssl rand -hex 24)
docker compose -f deploy/compose.yaml up --build       # runs the example folders; point the volumes at yours
curl -s -X POST localhost:8080/v1/run -H "Authorization: Bearer $AGENT_SERVICE_TOKEN" \
  -H 'content-type: application/json' -d '{"input": "Where is NW-10001?", "on_behalf_of": "ticket-1042"}'
```

For staging and production: build a versioned image with your asset folder (`deploy/Dockerfile.asset`), put each
environment's settings in `deploy/env/<env>.env`, inject secrets from your secret manager, and apply
`deploy/kubernetes/`. Full guide: [`deploy/README.md`](../deploy/README.md).

---

## Checklist before another team installs your asset

- [ ] `accelerator validate <asset>` shows no errors
- [ ] Every customer-specific value is in config (prompt variables, `scope`, thresholds), not in code
- [ ] Secrets are `${env:...}` or `${file:...}` references
- [ ] `card` fields are filled in and `ASSET.md` is regenerated and committed
- [ ] `audit.identity` names a service account
- [ ] The eval suite has a pinned `baseline.json` that is current (`validate` flags a stale one)
- [ ] `service.auth_token` (agent) / `http.auth_token` (remote MCP) is set by reference
