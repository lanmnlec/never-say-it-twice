**Their words:**
Yes, start step 2

**What I did:**
I built step 2, writing the tests first: redaction and the deny on hand edits to the memory files.
- I added smoke tests that keep rules full of fake secrets. The fakes are assembled at run time so the test file itself never trips a secret scanner. The tests check that none of the secrets reach memory.json, MEMORY.md or .state/, and that paths, short commit hashes and harmless env values survive. They also check the hand-edit deny for Edit, Write, a shell redirect, `sed -i` and `rm`, and that reading and ordinary edits pass untouched.
- I wrote the real redact.py, which works in two layers:
  - It masks the exact values from every .env file in the project (any shape, nested too, skipping .example/.sample files and harmless values like `true` or `development`).
  - It masks patterns: known key prefixes, JWTs, private key blocks, the password inside a URL, Bearer tokens, `SECRET_KEY=value`, and long random blobs.
- I wrote guard.py and wired it into PreToolUse. It denies Edit/Write/MultiEdit/NotebookEdit on .claude/never-say-it-twice/ and on graduated .claude/rules/nst-*.md files. It also denies shell commands that write to them, points to `nst` instead, and logs a "block" audit line (redacted).
- I fixed a bug the tests caught: absolute paths under macOS /var did not match the symlink-resolved project root.
- ./check's secret scanner flagged a comment in redact.py that looked like a URL with a password. I reworded the comment.
- My spot check found "token: see the docs" was being masked. I narrowed the `key: value` rule to values with a digit or symbol, and added regression tests.
- I ran the results: smoke test 53 PASS, 0 FAIL. `claude plugin validate` passed. ./check: no secrets, plugin valid; README still FAILs, which is planned for step 10.

**Files changed:**
- solution/lib/nst/redact.py
- solution/lib/nst/guard.py (new)
- solution/lib/nst/hooks.py
- solution/lib/nst/paths.py
- tests/smoke.sh
- .worklog/2026-12-13T195255Z-step2-redaction-guard.md

**Where it stands:**
Step 2 is done and tested. Waiting for their OK on step 3 (capture in UserPromptSubmit). Nothing is committed, as they asked.
