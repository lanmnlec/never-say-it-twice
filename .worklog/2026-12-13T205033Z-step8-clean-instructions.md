**Their words:**
Yes, start step 8

**What I did:**
I built step 8, writing the tests first: clean instructions.
- I added smoke checks for:
  - `nst keep` refusing a near-duplicate, pointing to update/--supersedes, exiting non-zero and storing nothing; two different rules that share words both being kept.
  - `--supersedes`, and MEMORY.md history.
  - A reversed decision ("npm instead of pnpm") and a changed value (2 → 4 decimals) replacing the old rule automatically; the same rule said again not being stored twice.
  - A new rule naming the CLAUDE.md line it contradicts and asking to edit it in place, with Stop asking once only while the line is still there.
  - Session-start lint finding duplicates (also across nested CLAUDE.md), contradictions, dead backticked paths and missing npm scripts, with no flag on paths that exist.
  - `nst lint`.
  - Re-lint right after a CLAUDE.md edit.
- I wrote clean.py: Jaccard similarity, contradiction kinds (swapped "instead of", opposite polarity, using what another line replaces), value change, judge/supersede, CLAUDE.md discovery and lint, and related lines. I wired it into capture, `nst keep` (plus `--supersedes`, `nst lint`), SessionStart, PostToolUse on CLAUDE.md edits, and Stop.
- The tests found these problems, which I fixed:
  - Single digits were dropped from token sets.
  - "always" made different rules look like duplicates.
  - A numbers-only change superseded rules too eagerly; it now applies only when the user restates a rule in a prompt, not on `nst keep`.
  - The lint listed one contradiction per line using a replaced tool; it now groups them and orders findings by severity.
- I changed the budget test's data, not its checks: its 30 rules differed only by a number, so they were now correctly refused as near-duplicates. I replaced them with 30 genuinely different rules and fixed my own word-list length mistakes.
- I checked the lint on this repo's own CLAUDE.md (no findings) and on a messy sample (correct, no false positives).
- I ran the results: smoke test 285 PASS, 0 FAIL. `claude plugin validate` passed. ./check: no secrets; README FAIL as planned for step 10.

**Files changed:**
- solution/lib/nst/clean.py (new), hooks.py, cli.py
- tests/smoke.sh
- .worklog/2026-12-13T205033Z-step8-clean-instructions.md

**Where it stands:**
Step 8 is done and tested. Waiting for their OK on step 9 (graduation to .claude/rules and never-fired proposals). Nothing is committed, as they asked.
