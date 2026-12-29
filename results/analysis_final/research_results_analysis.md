# Research Results Analysis — RepoRAG-Agent (Provisional AI-Assisted)

> **Important:** All provisional correctness and claim-support labels are AI-assisted (`human_confirmed=false`) and pending manual confirmation via `human_confirmation_queue.csv`.

## Operational & Evidence-Recall Comparison (All 18 Questions, 54 Runs)

| Mode | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Mean Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 0.944 | 0.000 | 0.056 | 0.944 | 0.694 | 0.694 | 0.630 | 5.57 | 4102.3 | 0.00 |
| `agent` | 1.000 | 0.000 | 0.000 | 1.000 | 0.903 | 0.903 | 0.884 | 10.05 | 8891.3 | 3.44 |
| `agent_verified` | 0.833 | 0.056 | 0.111 | 0.833 | 0.764 | 0.875 | 0.713 | 26.59 | 18297.3 | 3.72 |

## Provisional Gold-Fact Presence (Evaluable Non-Failed Runs, AI-Assisted)

| Mode | Evaluable Facts | PRESENT | PARTIALLY_PRESENT | MISSING | Provisional Presence Rate | Present + Partial Rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 57 | 35 | 16 | 6 | 0.614 | 0.895 |
| `agent` | 61 | 48 | 10 | 3 | 0.787 | 0.951 |
| `agent_verified` | 55 | 39 | 9 | 7 | 0.709 | 0.873 |

## Key Findings by Difficulty
- **Local (`n=6`):** All three modes achieve `1.000` Gold File Recall, `1.000` Gold Span Recall, and `1.000` citation validity. Standard single-pass RAG is fastest (`5.26s` vs `7.66s` agent, `23.82s` verified).
- **Cross-file (`n=6`):** Iterative exploration raises Gold Span Recall from `0.583` (`standard`) to **`0.833`** (`agent` and `agent_verified`) with `1.000` citation validity.
- **Multi-hop (`n=6`):** Iterative exploration delivers the largest gain: **`0.875` File / `0.819` Span Recall** vs `0.306` / `0.306` (`standard`, **`+0.513` Span Recall**). `agent_verified` drops to `0.458` / `0.306` end-to-end due to `1` abstention (`rel-multi-1`) and `2` batch-truncation failures (`rtc-multi-2`, `ars-multi-2`).
