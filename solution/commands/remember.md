---
description: Keep a project rule, with its reason (never-say-it-twice)
argument-hint: "<rule> [because <reason>]"
allowed-tools: Bash(nst:*)
---

Keep this as a lasting project rule with the `nst` CLI: $ARGUMENTS

Split it into the rule (an instruction) and the reason, then run exactly one command:
`nst keep "<rule>" --why "<reason>"`, adding `--paths "<glob>"` only if it applies to certain files and
`--until "<condition>"` only if it ends. If `nst` says it is too close to an existing rule, use
`nst update <id> "..."` or `--supersedes <id>` as it suggests. Then say in one line what was kept.
