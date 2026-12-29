# Analysis Limitations — Experiment V1

1. **Account balance exhaustion (HTTP 402):** 13 of 54 runs failed due to insufficient DeepSeek account balance (`ars-local-2` `agent_verified` and all 12 runs of `ars-cross-1`, `ars-cross-2`, `ars-multi-1`, `ars-multi-2`). These are infrastructure/billing failures, **not** QA reasoning failures.
2. **Single output-truncation failure:** `rtc-multi-2` `agent_verified` hit `max_output_tokens=4096` in verification batch `C1` (`reporag-verify-v3`). It is preserved as an observed verification failure.
3. **Claim-cap truncation:** 2 `agent_verified` runs exceeded `max_claims=40` (`7` unverified claims total) and were honestly marked `partial_verification` / `incomplete_coverage`.
4. **Independent labels pending:** `gold_fact_review.csv` and `claim_support_review.csv` contain blank reviewer columns; verifier self-reported support (`0.9339`) is **not** independent ground truth.
5. **Sample size:** `n=18` total (`n=14` billing-unaffected for A vs. B, `n=13` for three-mode billing-unaffected, `n=12` fully observed three-mode) supports directional analysis, not broad statistical significance claims.
