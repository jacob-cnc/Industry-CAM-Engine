# Retired debug / export scripts (May 2026) - debug campaign E4, 2026-12-09

These `scripts/_*.py` were written against the May 2026 engine (before the
2026-05-20 reorganisation settled, G7 diameter mode and the arc G-code fix).
The `_export_*` ones produced the "Old arc format - DO NOT RUN" programs in
`reference/CAD Reference/Engine Output/`. Nothing imports them and they were
never maintained (structure-cleanup log 2026-11-12, item 7).

Kept here for history only. Do not run them: some write into
`reference/CAD Reference/Engine Output/` and would overwrite the reference
programs with outdated output. Current tools: `scripts/regression/regen.py`
(headless regeneration through the real Program tab) and `scripts/run_tests.sh`.
