# Verification Tradeoffs — `agent_verified` vs. `agent`

- Total verified claims inspected: **`349`**
- Verifier self-reported counts: `SUPPORTED=328`, `PARTIALLY_SUPPORTED=13`, `UNSUPPORTED=8`
- Provisional AI-assisted review counts: `SUPPORTED=333`, `PARTIALLY_SUPPORTED=8`, `UNSUPPORTED=3`, `CAVEAT=5`
- **Cost overhead:** `agent_verified` averages **`26.59s`** latency (`2.65×` `agent`, `4.77×` `standard`) and **`18,297.3` tokens** (`2.06×` `agent`, `4.46×` `standard`).
- **Key benefit:** Detects real overgeneralizations (`ars-local-1 C12`, `rel-cross-1 C11`, `rel-local-2 C8`) and missing-symbol claims (`ars-cross-2 C17, C18`).
- **Key friction:** Deterministic regex checks falsely downgraded 5 valid claims (`rtc-local-1 C8, C9, C14`, `ars-cross-2 C1`, `ars-multi-1 C30`); meta-caveats about absent evidence were flagged `UNSUPPORTED` due to missing `[S#]`; 2 multi-hop runs failed with `max_output_tokens=4096` in verification batches.
