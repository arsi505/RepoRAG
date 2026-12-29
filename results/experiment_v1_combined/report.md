# RepoRAG-Agent Experimental Evaluation Report

- Benchmark questions: 18
- Recorded runs: 54

## Overall A/B/C Comparison

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Mean Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 18 | 0.944 | 0.000 | 0.056 | 0.944 | 0.694 | 0.694 | 0.630 | 5.57 | 4102.3 |
| `agent` | 18 | 1.000 | 0.000 | 0.000 | 1.000 | 0.903 | 0.903 | 0.884 | 10.05 | 8891.3 |
| `agent_verified` | 18 | 0.833 | 0.056 | 0.111 | 0.833 | 0.764 | 0.875 | 0.713 | 26.59 | 18297.3 |

## Breakdown by Question Type

### `cross_file`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 6 | 0.778 | 0.583 | 1.000 | 3.88 |
| `agent` | 6 | 0.833 | 0.833 | 1.000 | 9.00 |
| `agent_verified` | 6 | 0.833 | 0.833 | 1.000 | 21.53 |

### `local`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 6 | 1.000 | 1.000 | 1.000 | 5.26 |
| `agent` | 6 | 1.000 | 1.000 | 1.000 | 7.66 |
| `agent_verified` | 6 | 1.000 | 1.000 | 1.000 | 23.82 |

### `multi_hop`

| Mode | Runs | Gold File Recall | Gold Span Recall | Citation Valid | Mean Latency (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `standard` | 6 | 0.306 | 0.306 | 0.833 | 7.56 |
| `agent` | 6 | 0.875 | 0.819 | 1.000 | 13.49 |
| `agent_verified` | 6 | 0.458 | 0.306 | 0.500 | 34.42 |
