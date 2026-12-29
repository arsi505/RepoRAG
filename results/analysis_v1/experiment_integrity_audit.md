# Experiment V1 Integrity Audit

## Checks
- Benchmark questions: **18** (`sha256: 8bb32e4e29a574e3...`)
- Total recorded runs in `runs.jsonl`: **54** (matches `summary.json`: **True**)
- Unique `(question_id, mode)` pairs: **54** (duplicates: **0**)
- Protocol version: `reporag-eval-runner-v3` / `reporag-verify-v3`
- Model / Provider: `deepseek` / `deepseek-flash`
- Retrieval: `hybrid` (`evidence_scope=all`, `context_k=5`)
- Limits: `max_output_tokens=4096`, `timeout_seconds=60.0`, `max_retries=0`, `max_claims=40`, `verification_batch_size=12`

## Classification Breakdown (All 54 Runs)

| Class | Count |
| --- | ---: |
| `billing_http_402` | 13 |
| `budget_exhausted_answered` | 1 |
| `completed` | 36 |
| `evidence_abstention` | 1 |
| `output_truncation_failure` | 1 |
| `partial_verification` | 2 |

## Resource Accounting
- Total LLM calls: **224**
- Total tool calls: **96**
- Runs with reported token usage: **42 / 54**
- Reported tokens: **390,083** (`274,370` input + `115,713` output)

## Non-Billing Truncation Failures
- `rtc-multi-2` / `agent_verified`: Claim verification batch starting at C1 failed: Generation reached the configured output-token limit. Retry with a larger --max-output-tokens value.

## HTTP 402 Billing Failures (13 Runs)
- `ars-local-2` / `agent_verified`: Claim verification batch starting at C13 failed: DeepSeek account has insufficient balance
- `ars-cross-1` / `standard`: QAServiceError: Generation failed: DeepSeek account has insufficient balance
- `ars-cross-1` / `agent`: AgentControllerError: Agent planner generation failed: DeepSeek account has insufficient balance
- `ars-cross-1` / `agent_verified`: AgentControllerError: Agent planner generation failed: DeepSeek account has insufficient balance
- `ars-cross-2` / `standard`: QAServiceError: Generation failed: DeepSeek account has insufficient balance
- `ars-cross-2` / `agent`: AgentControllerError: Agent planner generation failed: DeepSeek account has insufficient balance
- `ars-cross-2` / `agent_verified`: AgentControllerError: Agent planner generation failed: DeepSeek account has insufficient balance
- `ars-multi-1` / `standard`: QAServiceError: Generation failed: DeepSeek account has insufficient balance
- `ars-multi-1` / `agent`: AgentControllerError: Agent planner generation failed: DeepSeek account has insufficient balance
- `ars-multi-1` / `agent_verified`: AgentControllerError: Agent planner generation failed: DeepSeek account has insufficient balance
- `ars-multi-2` / `standard`: QAServiceError: Generation failed: DeepSeek account has insufficient balance
- `ars-multi-2` / `agent`: AgentControllerError: Agent planner generation failed: DeepSeek account has insufficient balance
- `ars-multi-2` / `agent_verified`: AgentControllerError: Agent planner generation failed: DeepSeek account has insufficient balance
