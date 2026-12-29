# RepoRAG-Agent Experimental Evaluation Report

- Benchmark questions: 18
- Recorded runs: 9

## Overall A/B/C Comparison

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Mean Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 3 | 1.000 | 0.000 | 0.000 | 1.000 | 1.000 | 1.000 | 0.778 | 8.76 | 3936.3 |
| `agent` | 3 | 1.000 | 0.000 | 0.000 | 1.000 | 1.000 | 1.000 | 0.778 | 11.19 | 9273.0 |
| `agent_verified` | 3 | 0.667 | 0.000 | 0.333 | 0.667 | 0.667 | 1.000 | 0.667 | 22.58 | 9590.3 |

## Breakdown by Question Type

### `cross_file`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 1 | 1.000 | 1.000 | 1.000 | 3.75 |
| `agent` | 1 | 1.000 | 1.000 | 1.000 | 6.42 |
| `agent_verified` | 1 | 1.000 | 1.000 | 1.000 | 26.25 |

### `local`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 1 | 1.000 | 1.000 | 1.000 | 12.24 |
| `agent` | 1 | 1.000 | 1.000 | 1.000 | 8.83 |
| `agent_verified` | 1 | 1.000 | 1.000 | 1.000 | 21.66 |

### `multi_hop`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 1 | 1.000 | 0.333 | 1.000 | 10.29 |
| `agent` | 1 | 1.000 | 0.333 | 1.000 | 18.31 |
| `agent_verified` | 1 | 0.000 | 0.000 | 0.000 | 19.83 |
