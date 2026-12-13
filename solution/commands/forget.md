---
description: Drop a project rule that no longer applies (never-say-it-twice)
argument-hint: "<id or words from the rule>"
allowed-tools: Bash(nst:*)
---

The user wants this rule dropped: $ARGUMENTS

If it is an id like `m3`, run `nst drop m3`. Otherwise run `nst list`, find the one rule that matches,
and run `nst drop <id>`. If several match, ask which. Say in one line what was dropped.
