# Experiment Integrity Summary — Consolidated 54-Run Dataset

- Benchmark: `evaluation/benchmark_v1.jsonl` (`18` questions, `sha256: 8bb32e4e29a574e3...`)
- Total observations: **`54`** (`54` unique `(question_id, mode)` pairs, `0` duplicates)
- Provenance: `41` from `experiment_v1` + `13` from `experiment_v1_recovery`
- Remaining HTTP 402 billing failures: **`0`**
- Remaining non-billing execution failures: **`3`**
  - `rtc-multi-2` / `agent_verified` (`verification_failed`): Claim verification batch starting at C1 failed: Generation reached the configured output-token limit. Retry with a larger --max-output-tokens value.
  - `ars-multi-1` / `standard` (`failed`): QAServiceError: Generation failed: Generation reached the configured output-token limit. Retry with a larger --max-output-tokens value.
  - `ars-multi-2` / `agent_verified` (`verification_failed`): Claim verification batch starting at C13 failed: Generation reached the configured output-token limit. Retry with a larger --max-output-tokens value.

All original pilot, replay, experiment_v1, and experiment_v1_recovery files remain unmodified.
