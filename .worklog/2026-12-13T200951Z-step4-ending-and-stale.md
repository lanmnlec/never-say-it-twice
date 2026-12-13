**Their words:**
Yes, start step 4

**What I did:**
I built step 4, writing the tests first: ending rules when their condition is met, and flagging rules whose code moved or vanished.
- I added 44 smoke checks:
  - Every end condition: merged branch, tag, new tag, date, commit, exists, gone, contains, version.
  - That a merge older than the rule and tags older than the rule don't count.
  - That a branch merged and then deleted still ends the rule.
  - The ENDED notice, given once.
  - MEMORY.md history.
  - Staleness for a renamed identifier, removed npm script, removed make target and moved file ("moved to …?").
  - A stale rule coming back to active.
  - `nst check`.
- In until.py I added the condition checks. When a rule is kept it now records an anchor (HEAD and the existing tags), so only what happens after the rule counts. `nst --until` also accepts plain words ("the redesign is merged").
- I wrote stale.py (a snapshot of the files, globs, code identifiers and npm/make scripts a rule mentions, and the check that they still exist, ignoring CLAUDE.md and the memory files) and lifecycle.py (enrich on keep, check_all).
- I wired SessionStart to run the checks and announce ENDED rules once and STALE rules with what is gone. I also added `nst check`; `nst update` re-snapshots the rule.
- The tests caught a real bug: redaction masked the 40-hex commit SHA in the anchor, so "merged" checks were wrong. I exempted only the anchor's SHA (only when it is a real SHA). I added a test that a 40-hex value in rule text is still masked.
- I shortened the context: the full `nst` path is now given once and plain `nst` is used elsewhere.
- I ran the results: smoke test 156 PASS, 0 FAIL. `claude plugin validate` passed. ./check: no secrets; README FAIL as planned for step 10.

**Files changed:**
- solution/lib/nst/until.py, stale.py (new), lifecycle.py (new), hooks.py, cli.py, guard.py, redact.py
- tests/smoke.sh
- .worklog/2026-12-13T200951Z-step4-ending-and-stale.md

**Where it stands:**
Step 4 is done and tested. Waiting for their OK on step 5 (recall: global budget, scoped rules at the right moment, BM25, shown-ledger). Nothing is committed, as they asked.
