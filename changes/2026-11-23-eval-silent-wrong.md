`ask_eval` now separates silent wrong answers from honest failures. A failed
answer case that still returned an answer (no refusal, clarification or
confirmation request) is counted under `metrics.silent_wrong` and printed as
"Silent wrong answers: N/M answer cases"; each result row carries
`failure_kind` (`null`, `"honest"` or `"silent_wrong"`). A starting suite of
silent-wrong shapes ships as `tests/fixtures/eval_silent_wrong.json`.
