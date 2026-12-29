# RepoRAG-Agent Experimental Evaluation Report

- Benchmark questions: 18
- Recorded runs: 13

## Overall A/B/C Comparison

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Mean Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 4 | 0.750 | 0.000 | 0.250 | 0.750 | 0.542 | 0.542 | 0.375 | 6.26 | 3470.7 |
| `agent` | 4 | 1.000 | 0.000 | 0.000 | 1.000 | 0.875 | 0.875 | 0.854 | 14.46 | 12518.8 |
| `agent_verified` | 5 | 0.800 | 0.000 | 0.200 | 0.800 | 0.800 | 1.000 | 0.667 | 37.08 | 23258.4 |

## Breakdown by Question Type

### `cross_file`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 2 | 0.833 | 0.500 | 1.000 | 3.64 |
| `agent` | 2 | 1.000 | 1.000 | 1.000 | 12.58 |
| `agent_verified` | 2 | 1.000 | 1.000 | 1.000 | 31.09 |

### `local`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 0 | 0.000 | 0.000 | 0.000 | n/a |
| `agent` | 0 | 0.000 | 0.000 | 0.000 | n/a |
| `agent_verified` | 1 | 1.000 | 1.000 | 1.000 | 42.63 |

### `multi_hop`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 2 | 0.250 | 0.250 | 0.500 | 8.89 |
| `agent` | 2 | 0.750 | 0.708 | 1.000 | 16.33 |
| `agent_verified` | 2 | 0.500 | 0.167 | 0.500 | 40.29 |
