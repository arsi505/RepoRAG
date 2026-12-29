# Limitations and Threats to Validity

1. **Small benchmark (`n=18`, 3 repositories):** Paired differences show strong directional evidence on multi-hop retrieval (`+0.513` Span Recall), but cannot establish broad statistical significance across arbitrary software ecosystems.
2. **Single stochastic trial per configuration:** Each `(question, mode)` was executed once (`temperature` / default model sampling); run-to-run variance is not measured.
3. **AI-assisted provisional review (`human_confirmed=false`):** Lexical/heuristic gold-fact checks and verifier-aligned claim checks are preliminary and **not** independent human grading.
4. **Operational vs. quality separation:** The 3 remaining `max_output_tokens=4096` failures (`ars-multi-1` `standard`, `rtc-multi-2` `agent_verified`, `ars-multi-2` `agent_verified`) depress end-to-end operational recall relative to intermediate retrieval recall.
5. **Verifier sensitivity:** Deterministic symbol regexes can cause conservative false downgrades, and meta-caveats lacking `[S#]` citations are flagged `UNSUPPORTED`.
