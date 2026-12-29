# RepoRAG-Agent Experimental Evaluation Report

- Benchmark questions: 18
- Recorded runs: 54

## Overall A/B/C Comparison

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Mean Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 18 | 0.778 | 0.000 | 0.222 | 0.778 | 0.574 | 0.574 | 0.546 | 4.30 | 4237.6 |
| `agent` | 18 | 0.778 | 0.000 | 0.222 | 0.778 | 0.708 | 0.708 | 0.694 | 7.17 | 7854.9 |
| `agent_verified` | 18 | 0.611 | 0.056 | 0.333 | 0.611 | 0.542 | 0.653 | 0.528 | 17.65 | 15770.6 |

## Breakdown by Question Type

### `cross_file`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 6 | 0.500 | 0.417 | 0.667 | 2.85 |
| `agent` | 6 | 0.500 | 0.500 | 0.667 | 5.05 |
| `agent_verified` | 6 | 0.500 | 0.500 | 0.667 | 11.42 |

### `local`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 6 | 1.000 | 1.000 | 1.000 | 5.26 |
| `agent` | 6 | 1.000 | 1.000 | 1.000 | 7.66 |
| `agent_verified` | 6 | 0.833 | 0.833 | 0.833 | 20.28 |

### `multi_hop`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 6 | 0.222 | 0.222 | 0.667 | 4.79 |
| `agent` | 6 | 0.625 | 0.583 | 0.667 | 8.78 |
| `agent_verified` | 6 | 0.292 | 0.250 | 0.333 | 21.25 |
