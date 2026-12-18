# Deploy runbook

1. Run the eval gate against the candidate model: `accelerator eval gate <suite.yaml> --model <candidate>`.
2. Deploy only if the gate passes.
3. After deploy, pin the new baseline: `accelerator eval pin <suite.yaml> --from-report <report.json>`.
