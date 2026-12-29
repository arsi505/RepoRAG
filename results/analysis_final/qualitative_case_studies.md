# Qualitative Case Studies — Experiment V1 Combined

1. **Agentic retrieval beats standard (`rtc-multi-2`, `multi_hop`):** `standard` scored `0.00` Gold Span Recall; `agent` found **`1.00`** via multi-step navigation.
2. **Successful cross-file exploration (`ars-cross-2`, `cross_file`):** `standard` scored `0.00` Gold Span Recall; both `agent` and `agent_verified` achieved **`1.00`** across `src/main.cpp`, `src/shell.h`, and `src/shell.cpp`.
3. **Verifier catches genuine overstatement (`ars-local-1 C12`, `UNSUPPORTED`):** Claimed *"Every token that is not one of `<`, `>`, or `>>` is appended to `clean_args`"*; verifier caught that redirection filenames are also excluded.
4. **Verifier catches overgeneralization (`rel-cross-1 C11`, `PARTIALLY_SUPPORTED`):** Caught that `organizationMember.findUnique` is not executed on *every* request (throws occur earlier on invalid header/JWT).
5. **Deterministic provenance false downgrade (`ars-cross-2 C1`, `PARTIALLY_SUPPORTED`):** `src/main.cpp` line 1 literally contains `#include "shell.h"`, yet the backticked filename triggered an unmatched-symbol downgrade.
6. **Evidence-based abstention (`rel-multi-1`, `agent_verified`):** Abstained cleanly with `insufficient_evidence` rather than fabricating ungrounded workflow details.
7. **Verification-output truncation (`rtc-multi-2`, `ars-multi-2`):** Both `agent_verified` runs retrieved `1.00` Gold Span Recall before failing in verification batch `C1` / `C13` (`max_output_tokens=4096`).
8. **Where standard suffices (`local`, `n=6`):** All three modes hit `1.000` File/Span Recall, so `standard` (`5.26s`, `2,423`–`4,102` tokens) is the most cost-effective choice for localized questions.
