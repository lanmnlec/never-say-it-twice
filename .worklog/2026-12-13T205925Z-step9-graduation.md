**Their words:**
Yes, start step 9

**What I did:**
I built step 9, writing the tests first: graduation and never-fired rules.
- I added 24 smoke checks:
  - A confirmed path-scoped rule is written to .claude/rules/nst-<id>.md, with `paths:` frontmatter, its reason and how to change it. Global and unconfirmed rules don't graduate; a rule graduates once confirmed, or when it is automatic and used 3+ times on a later day.
  - A graduated rule isn't injected again on its own files, but its use still counts.
  - Hand edits to the file are denied, and it isn't linted as a duplicate.
  - The file is removed when the rule is dropped, superseded or ends. MEMORY.md and the audit log record the graduation.
  - A scoped rule that never fired in 10 sessions is proposed with `nst drop <id>` and never deleted automatically; a rule that fired is not proposed; `nst dismiss` stops the proposal.
- I wrote graduate.py, which syncs rule files inside every store save so a file can never drift from memory.json and orphans are cleaned up. I added a counter of sessions without firing (reset on any recall or deny), the session-start proposal, `nst graduate [id]` and `nst dismiss <id>`.
- All tests passed on the first run, so I looked at a generated file by hand. I searched the installed Claude Code binary for `paths:` frontmatter support, but it was inconclusive because the code is minified; the format follows Claude Code's memory docs. I told them the step-10 model eval is where this gets confirmed end to end.
- I ran the results: smoke test 309 PASS, 0 FAIL. `claude plugin validate` passed. ./check: no secrets; README FAIL as planned for step 10.

**Files changed:**
- solution/lib/nst/graduate.py (new), store.py, recall.py, hooks.py, cli.py
- tests/smoke.sh
- .worklog/2026-12-13T205925Z-step9-graduation.md

**Where it stands:**
Step 9 is done and tested. Waiting for their OK on step 10 (skill, commands, demo project, model eval, README, marketplace owner, ./check). Nothing is committed, as they asked.
