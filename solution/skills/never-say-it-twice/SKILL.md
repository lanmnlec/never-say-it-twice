---
name: never-say-it-twice
description: Reference for the project memory kept by the never-say-it-twice hooks. Use when the user asks what the project remembers, wants to correct, drop, confirm or add a rule, or a hook message mentions `nst`.
---

# never-say-it-twice

The hooks already do the work: they keep decisions from the user's messages, bring rules back where
they apply, end them when their condition is met, learn from failed commands and block broken rules.
Your part is to keep that memory accurate. That needs no permission from the user.

`*` after an id (`[m3*]`) means kept automatically and not yet confirmed.

| To | Run |
|---|---|
| see what is kept | `nst list` (`--all` for ended ones) |
| fix wording, reason or scope | `nst update m3 "new text" --why "..." --paths "src/x/**" --until "merged:branch"` |
| confirm an automatic rule | `nst confirm m3` |
| drop a rule that no longer applies | `nst drop m3` |
| keep a rule by hand | `nst keep "Use pnpm, not npm" --why "lockfile is pnpm-lock.yaml"` |
| replace an old rule | `nst keep "..." --supersedes m3` |
| block something | `nst keep "..." --enforce-command 'regex'` / `--enforce-paths 'glob'` / `--enforce-content 'regex'` (`--block` = always) |
| check endings and stale rules | `nst check` |
| lint CLAUDE.md files | `nst lint` |

End conditions for `--until`: `merged:<branch>`, `tag:<glob>`, `newtag:`, `date:YYYY-MM-DD`,
`commit:<regex>`, `exists:<path>`, `gone:<path>`, `contains:<path>::<text>`, `version:>=x.y.z`,
or plain words ("the redesign is merged").

Never edit `.claude/never-say-it-twice/` or `.claude/rules/nst-*.md` by hand: use `nst`.
When a hook says a CLAUDE.md line contradicts a rule, edit that line in place; don't add a second one.
