# Paired Comparisons — Experiment V1

> Independent human-confirmed answer accuracy and claim-support metrics are **pending manual review** in `gold_fact_review.csv` and `claim_support_review.csv`.

## A. All 18 Questions (Primary Failure-Inclusive Operational View) (n=18)

Includes all 13 HTTP 402 billing failures and 1 output-truncation failure in denominators.

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Median Latency (s) | Mean Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 18 | 0.778 | 0.000 | 0.222 | 0.778 | 0.574 | 0.574 | 0.546 | 4.30 | 3.78 | 4237.6 | 0.00 |
| `agent` | 18 | 0.778 | 0.000 | 0.222 | 0.778 | 0.708 | 0.708 | 0.694 | 7.17 | 7.05 | 7854.9 | 2.56 |
| `agent_verified` | 18 | 0.611 | 0.056 | 0.333 | 0.611 | 0.542 | 0.653 | 0.528 | 17.65 | 17.54 | 15770.6 | 2.78 |

## B. Paired Standard vs. Agent (Billing-Unaffected) (n=14)

Excludes the 4 ArsiShell questions that failed with HTTP 402 in both `standard` and `agent`.

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Median Latency (s) | Mean Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 14 | 1.000 | 0.000 | 0.000 | 1.000 | 0.738 | 0.738 | 0.702 | 5.37 | 4.42 | 4237.6 | 0.00 |
| `agent` | 14 | 1.000 | 0.000 | 0.000 | 1.000 | 0.911 | 0.911 | 0.893 | 8.79 | 7.64 | 7854.9 | 3.29 |
| `agent_verified` | 14 | 0.786 | 0.071 | 0.143 | 0.786 | 0.696 | 0.839 | 0.679 | 22.48 | 21.80 | 15770.6 | 3.57 |

## C. Three-Mode Billing-Unaffected Subset (n=13)

Excludes all questions where any mode hit HTTP 402 (`ars-local-2`, `ars-cross-1/2`, `ars-multi-1/2`).

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Median Latency (s) | Mean Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 13 | 1.000 | 0.000 | 0.000 | 1.000 | 0.718 | 0.718 | 0.679 | 5.48 | 4.44 | 4343.9 | 0.00 |
| `agent` | 13 | 1.000 | 0.000 | 0.000 | 1.000 | 0.904 | 0.904 | 0.885 | 8.93 | 8.10 | 8175.5 | 3.38 |
| `agent_verified` | 13 | 0.846 | 0.077 | 0.077 | 0.846 | 0.750 | 0.827 | 0.731 | 22.56 | 22.20 | 16389.2 | 3.54 |

## D. Fully Observed Three-Mode Subset (No Billing or Verification Failure) (n=12)

Excludes HTTP 402 questions and `rtc-multi-2` (verification batch C1 output truncation).

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Median Latency (s) | Mean Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 12 | 1.000 | 0.000 | 0.000 | 1.000 | 0.778 | 0.778 | 0.736 | 5.33 | 4.42 | 3992.0 | 0.00 |
| `agent` | 12 | 1.000 | 0.000 | 0.000 | 1.000 | 0.896 | 0.896 | 0.875 | 8.93 | 7.64 | 8087.2 | 3.42 |
| `agent_verified` | 12 | 0.917 | 0.083 | 0.000 | 0.917 | 0.812 | 0.812 | 0.792 | 22.06 | 20.54 | 16665.2 | 3.58 |

## E. Breakdown by Question Type (Three-Mode Billing-Unaffected Subset)

## Category: `local` (n=5)

Same eligible question set across A/B/C.

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Median Latency (s) | Mean Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 5 | 1.000 | 0.000 | 0.000 | 1.000 | 1.000 | 1.000 | 1.000 | 5.53 | 3.23 | 2423.0 | 0.00 |
| `agent` | 5 | 1.000 | 0.000 | 0.000 | 1.000 | 1.000 | 1.000 | 1.000 | 7.81 | 7.18 | 5689.2 | 3.00 |
| `agent_verified` | 5 | 1.000 | 0.000 | 0.000 | 1.000 | 1.000 | 1.000 | 1.000 | 20.06 | 22.36 | 14175.8 | 3.60 |

## Category: `cross_file` (n=4)

Same eligible question set across A/B/C.

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Median Latency (s) | Mean Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 4 | 1.000 | 0.000 | 0.000 | 1.000 | 0.750 | 0.750 | 0.625 | 4.00 | 4.07 | 3812.2 | 0.00 |
| `agent` | 4 | 1.000 | 0.000 | 0.000 | 1.000 | 0.750 | 0.750 | 0.750 | 7.20 | 7.02 | 6348.2 | 3.50 |
| `agent_verified` | 4 | 1.000 | 0.000 | 0.000 | 1.000 | 0.750 | 0.750 | 0.750 | 16.76 | 17.54 | 14199.5 | 4.00 |

## Category: `multi_hop` (n=4)

Same eligible question set across A/B/C.

| Mode | Runs | Completion | Abstention | Error | Citation Valid | Gold File Recall | Interm. File Recall | Gold Span Recall | Mean Latency (s) | Median Latency (s) | Mean Tokens | Mean Tools |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 4 | 1.000 | 0.000 | 0.000 | 1.000 | 0.333 | 0.333 | 0.333 | 6.89 | 6.67 | 7276.8 | 0.00 |
| `agent` | 4 | 1.000 | 0.000 | 0.000 | 1.000 | 0.938 | 0.938 | 0.875 | 12.07 | 11.21 | 13110.5 | 3.75 |
| `agent_verified` | 4 | 0.500 | 0.250 | 0.250 | 0.500 | 0.438 | 0.688 | 0.375 | 31.49 | 37.75 | 21345.8 | 3.00 |

