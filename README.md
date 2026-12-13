# House Rules

*Plugin name: `never-say-it-twice`.*

A Claude Code plugin that keeps a project's memory in hook code, so you never have to say the same thing twice.
The hooks capture, recall, end, learn and enforce. The model only confirms or corrects what they kept.

## Install

```
/plugin marketplace add lanmnlec/never-say-it-twice
/plugin install never-say-it-twice --marketplace lanmnlec/never-say-it-twice
```

To try it on a folder without installing: `./try-plugin <folder>`.

**Requirements:** Claude Code, `python3` (3.9 or newer, standard library only), `git`, and bash (macOS bash 3.2 is enough).

**No network or model calls.** Every decision is made by plain, deterministic Python.

## The six jobs

### 1. Remember what was agreed, and why
When you say something like "Maria from finance decided invoices must always round to 2 decimals, because the ledger
export rejects more", the UserPromptSubmit hook keeps it, in English or Spanish. It records:
- the rule
- the reason
- who decided it: *Maria (finance)*, relayed by your `git user.name`
- when
- any paths it mentions that exist

Questions and plain requests keep nothing. One-offs ("for now…") only get a suggested `nst keep` command, and Stop
asks you about it once. The next session starts with the rules, one line each:
`- [m3*] Use pnpm, never npm (why: lockfile is pnpm-lock.yaml; Maria (finance), 2026-12-13)`. A `*` means kept
automatically and not yet confirmed.

### 2. Know when a rule stops applying
"Don't touch checkout until the redesign is merged" gets an end condition. Supported conditions:
- `merged:<branch>`: merges older than the rule are ignored
- `tag:<glob>`, `newtag:`
- `date:`
- `commit:<regex>`
- `exists:` / `gone:<path>`
- `contains:<path>::<text>`
- `version:>=x.y.z`

The conditions are checked at session start, and an ended rule is announced once.

Each rule also snapshots what it mentions: files, globs, identifiers, and npm or make scripts. If one disappears, the
rule is marked **stale** with what is gone (and where it may have moved). If it comes back, the rule is active again.

### 3. Apply a rule only where it belongs
A path after "in/under/for", or a protected path, scopes the rule. A path named as the tool ("run `scripts/x.sh`") is
not a scope. Scoped rules are not shown at session start. They come back, once per session, when that place comes up:
- a file is read or edited in their folder
- a matching command runs
- a prompt matches their keywords or paths, or shares at least 2 terms by BM25

Global rules are ranked by violations and use, and capped at about 1,400 characters.

### 4. Learn from what went wrong
A failed command is recorded, redacted. Diagnostic commands are ignored, and so are code or test failures, which are
not lessons. A failure hidden by `; echo $?` still counts. When a related command succeeds soon after, a lesson is
kept as an instruction, with the error as its reason, for example
"Run `make test` instead of `sh scripts/run-tests.sh`" or "Run X before Y". The next session sees it. If the same
command fails the same way again, the lesson is enforced and that command is blocked.

### 5. Keep instructions clean
Near-duplicates are refused (token Jaccard), with a pointer to `nst update` or `--supersedes`. A reversed decision
replaces the old rule. A rule that contradicts a CLAUDE.md line names that file and line, and asks for it to be edited
in place.

All CLAUDE.md files are linted at session start, after every edit to one, and on `nst lint`: the root file, nested
files, `.claude/rules` and `CLAUDE.local.md`. The lint reports:
- duplicate lines
- contradictions
- backticked paths, npm scripts or make targets that no longer exist
- files that are too long

A confirmed path-scoped rule **graduates** to `.claude/rules/nst-<id>.md` with `paths:` frontmatter, so Claude Code
loads it natively. The file is removed when the rule ends. A scoped rule that never fired in 10 sessions is proposed for
removal, never deleted automatically.

### 6. Stop a rule being broken again
A rule with a forbidden action denies it in PreToolUse, with the rule and its reason, and doesn't invite a retry. The
forbidden action can be a command regex, a path glob, or added content. A retry, or your correction ("I told you not
to…"), counts a violation. At 2 violations the rule is a hard block. The one exception is when your own latest message
explicitly asks for that exact action.

Hand edits to the memory files are denied too, so every change goes through `nst`.

## The `nst` CLI

`solution/bin/nst`. The hooks tell the model its full path, and plain `nst` calls are auto-approved.

```
nst keep "Use pnpm, never npm" --why "lockfile" [--paths G] [--commands RX] [--keywords W] [--until COND]
         [--enforce-command RX] [--enforce-paths G] [--enforce-content RX] [--block] [--supersedes mN]
nst update mN ["new text"] [--why ...] [--paths ...] [--until ...] ...    nst confirm mN    nst drop mN
nst violation mN    nst list [--all]    nst check    nst lint    nst graduate [mN]    nst dismiss mN
```

The plugin also ships a short skill (`never-say-it-twice`) and three commands: `/remember`, `/memory` and `/forget`.

## What it writes, and where

Everything stays inside the project.

| Path | What |
|---|---|
| `.claude/never-say-it-twice/memory.json` | The source of truth: rules, lessons and history. |
| `.claude/never-say-it-twice/MEMORY.md` | A readable copy of memory.json. |
| `.claude/never-say-it-twice/.state/` | Gitignored scratch, capped in size: per-session notes and the audit log (one JSON line per inject, keep, dedupe, remind, block, exception, violation, lesson, end, stale or graduate). |
| `.claude/rules/nst-<id>.md` | Graduated path-scoped rules. |
| `CLAUDE.md` | Never written by the plugin. Only the model edits it, when a hook asks it to fix a line in place. |

**Secrets:** every string is redacted before it is written anywhere. That covers:
- the exact values from the project's `.env` files
- token, key and JWT patterns, private keys, credentials in URLs, and `KEY=value` pairs
- "the password is X" said in chat
- long random blobs

## Tests

- `bash tests/smoke.sh [filter]`: one named PASS/FAIL per behaviour, and the actual output on failure. **316 passed, 0 failed.**
- `tests/make-demo-project.sh <dir>`: builds a fake project with:
  - a branch to merge
  - a duplicated and a stale CLAUDE.md line
  - a test that only passes via `make test`
  - a `.env` with FAKE values
- `tests/eval-models.sh [--models haiku,sonnet] [--tries 3] [--jobs 1,…,6] [--keep]`: real `claude -p` sessions with
  `--plugin-dir solution --setting-sources project,local`, in fresh demo projects. It prints per-check results and keeps
  the logs in `tests/eval-results/` (gitignored). It finds `claude` even when it is a zsh alias, and stops clearly if
  it is not signed in.

## Eval results

Only short **Haiku** dry runs (1 try each) were done. The full 3-try Haiku + Sonnet run was not, to save usage.

| Run | Result |
|---|---|
| All six jobs, before fixes | 10/14 checks |
| Jobs 1, 2, 4, after fixes | 7/8 checks |

All four failures of the first run were real bugs, now fixed with smoke tests:
- A failure hidden by `; echo $?` taught no lesson.
- "Acknowledge in one line" was kept as a reason.
- Recall didn't say who decided.
- A secret typed in chat reached the session notes.

The one failure left in the second run was that last bug; it was fixed afterwards, and no eval has run since.

To reproduce: `tests/eval-models.sh --models haiku,sonnet --tries 3`.

## License

MIT
