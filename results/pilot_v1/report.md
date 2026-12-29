# RepoRAG-Agent Experimental Evaluation Report

- Benchmark questions: 18
- Recorded runs: 9

## Overall A/B/C Comparison

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Gold Span Recall | Mean Latency (s) | Mean Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 3 | 0.667 | 0.000 | 0.333 | 0.667 | 0.667 | 0.667 | 9.68 | 2435.5 |
| `agent` | 3 | 1.000 | 0.000 | 0.000 | 1.000 | 1.000 | 0.778 | 12.17 | 7435.7 |
| `agent_verified` | 3 | 0.000 | 0.000 | 1.000 | 0.000 | 0.000 | 0.000 | 213.05 | 10618.0 |

## Breakdown by Question Type

### `cross_file`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 1 | 1.000 | 1.000 | 1.000 | 4.43 |
| `agent` | 1 | 1.000 | 1.000 | 1.000 | 11.80 |
| `agent_verified` | 1 | 0.000 | 0.000 | 0.000 | 601.50 |

### `local`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 1 | 1.000 | 1.000 | 1.000 | 13.95 |
| `agent` | 1 | 1.000 | 1.000 | 1.000 | 9.29 |
| `agent_verified` | 1 | 0.000 | 0.000 | 0.000 | 20.11 |

### `multi_hop`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 1 | 0.000 | 0.000 | 0.000 | 10.67 |
| `agent` | 1 | 1.000 | 0.333 | 1.000 | 15.42 |
| `agent_verified` | 1 | 0.000 | 0.000 | 0.000 | 17.55 |
