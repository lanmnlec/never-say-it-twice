#!/usr/bin/env bash
# tests/smoke.sh: throwaway git repos, hook JSON piped to the plugin, one named PASS/FAIL per behaviour.
# Runs on macOS bash 3.2. Usage: tests/smoke.sh [name-filter]
set -u
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PLUGIN="$REPO/solution"
FILTER="${1:-}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/nst-smoke.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# A fake HOME, so we can prove the plugin writes nothing outside the project.
export HOME="$WORK/home"
mkdir -p "$HOME"
export CLAUDE_PLUGIN_ROOT="$PLUGIN"
export GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME="Test User" GIT_AUTHOR_EMAIL="test@example.invalid"
export GIT_COMMITTER_NAME="Test User" GIT_COMMITTER_EMAIL="test@example.invalid"

passes=0
fails=0
CURRENT=""

# ---------- helpers ----------
want() {  # want <name>: run the next checks only if the filter matches
  CURRENT="$1"
  [ -z "$FILTER" ] && return 0
  case "$1" in *"$FILTER"*) return 0 ;; esac
  return 1
}
pass() { passes=$((passes + 1)); printf '  PASS  %s\n' "$1"; }
fail() {
  fails=$((fails + 1)); printf '  FAIL  %s\n' "$1"
  if [ -n "${2:-}" ]; then printf '%s\n' "$2" | head -40 | sed 's/^/        | /'; fi
}
has() {  # has <name> <haystack> <needle>
  case "$2" in *"$3"*) pass "$1" ;; *) fail "$1" "expected to contain: $3
--- actual ---
$2" ;; esac
}
hasnt() {  # hasnt <name> <haystack> <needle>
  case "$2" in *"$3"*) fail "$1" "expected NOT to contain: $3
--- actual ---
$2" ;; *) pass "$1" ;; esac
}
truthy() {  # truthy <name> <shell-test...>  (detail on failure from $DETAIL)
  local name="$1"; shift
  if "$@"; then pass "$name"; else fail "$name" "${DETAIL:-}"; fi
  DETAIL=""
}

new_project() {  # new_project <name>: a git repo with one commit; sets P
  P="$WORK/$1"
  mkdir -p "$P"
  (cd "$P" && git init -q -b main && git config user.name "Test User" &&
    git config user.email "test@example.invalid" &&
    printf '# Demo\n' > README.md && git add -A && git commit -qm init)
}
hook() {  # hook <Event> <json>: pipe hook JSON to the plugin from inside $P
  printf '%s' "$2" | (cd "$P" && CLAUDE_PROJECT_DIR="$P" python3 "$PLUGIN/lib/run_hook.py" "$1")
}
nst() { (cd "$P" && CLAUDE_PROJECT_DIR="$P" "$PLUGIN/bin/nst" "$@"); }
ctx() {  # ctx <json>: the additionalContext (or reason) out of a hook answer
  printf '%s' "$1" | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
if not raw:
    sys.exit(0)
d = json.loads(raw)
h = d.get("hookSpecificOutput") or {}
print(h.get("additionalContext") or h.get("permissionDecisionReason") or d.get("reason") or d.get("systemMessage") or "")'
}
jfield() {  # jfield <json> <python expr over d>
  printf '%s' "$1" | python3 -c "import json,sys; d=json.loads(sys.stdin.read() or '{}'); print($2)"
}
mem() { cat "$P/.claude/never-say-it-twice/memory.json" 2>/dev/null; }
memmd() { cat "$P/.claude/never-say-it-twice/MEMORY.md" 2>/dev/null; }
audit() { cat "$P/.claude/never-say-it-twice/.state/audit.log" 2>/dev/null; }
start() { hook SessionStart "{\"session_id\":\"${2:-s1}\",\"source\":\"${1:-startup}\",\"cwd\":\"$P\",\"hook_event_name\":\"SessionStart\"}"; }

echo "never-say-it-twice smoke test"

# ---------- 1. skeleton ----------
if want "skeleton"; then
  echo "[skeleton]"
  out="$(python3 - "$PLUGIN/hooks/hooks.json" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1]))["hooks"]
need = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop"]
missing = [e for e in need if e not in d]
pre = " ".join(m.get("matcher", "") for m in d.get("PreToolUse", []))
for tool in ["Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "Read"]:
    if tool not in pre:
        missing.append("PreToolUse:" + tool)
print("ok" if not missing else "missing " + ",".join(missing))
EOF
)"
  has "hooks.json registers every hook event" "$out" "ok"

  new_project skel
  out="$(nst keep "Use pnpm, never npm" --why "the lockfile is pnpm-lock.yaml" 2>&1)"
  has "nst keep answers with the new id" "$out" "m1"
  m="$(mem)"
  has "memory.json holds the rule" "$m" "Use pnpm, never npm"
  has "memory.json holds the reason" "$m" "the lockfile is pnpm-lock.yaml"
  has "memory.json holds who said it (git user)" "$m" "Test User"
  out="$(jfield "$m" 'd["memories"][0]["at"][:4]')"
  truthy "memory.json holds when it was kept" test "$out" = "$(date -u +%Y)"
  md="$(memmd)"
  has "MEMORY.md renders the rule" "$md" "Use pnpm, never npm"
  has "MEMORY.md renders the reason" "$md" "the lockfile is pnpm-lock.yaml"
  has "MEMORY.md renders who" "$md" "Test User"
  out="$(nst list 2>&1)"
  has "nst list shows the rule" "$out" "[m1] Use pnpm, never npm"

  out="$(start startup s1)"
  c="$(ctx "$out")"
  has "SessionStart injects the rule, rule-first" "$c" "- [m1] Use pnpm, never npm (why: the lockfile is pnpm-lock.yaml; Test User, 20"
  has "SessionStart gives the full nst path" "$c" "$PLUGIN/bin/nst"
  has "SessionStart says memory upkeep needs no permission" "$c" "no permission"
  out2="$(jfield "$out" 'd["hookSpecificOutput"]["hookEventName"]')"
  truthy "SessionStart answer names its event" test "$out2" = "SessionStart"

  DETAIL="$(ls -la "$P/.claude/never-say-it-twice/.state" 2>&1)"
  truthy ".state/ is gitignored" grep -q '\*' "$P/.claude/never-say-it-twice/.state/.gitignore"
  st="$(cd "$P" && git status --porcelain)"
  hasnt "git status does not show .state/" "$st" ".state"
  a="$(audit)"
  has "audit log records keep" "$a" '"event": "keep"'
  has "audit log records inject" "$a" '"event": "inject"'

  out="$(printf 'not json at all' | (cd "$P" && python3 "$PLUGIN/lib/run_hook.py" UserPromptSubmit; echo "exit=$?"))"
  has "hook fails open on garbage input" "$out" "exit=0"
  cp "$P/.claude/never-say-it-twice/memory.json" "$WORK/mem.bak"
  printf '{broken' > "$P/.claude/never-say-it-twice/memory.json"
  out="$( (start startup s2; echo "exit=$?") 2>&1)"
  has "hook fails open on a broken memory.json" "$out" "exit=0"
  cp "$WORK/mem.bak" "$P/.claude/never-say-it-twice/memory.json"
  out="$(hook NoSuchEvent '{}'; echo "exit=$?")"
  has "hook fails open on an unknown event" "$out" "exit=0"

  left="$(find "$HOME" -mindepth 1 2>/dev/null | head -5)"
  truthy "nothing written outside the project (HOME untouched)" test -z "$left"
  pyc="$(find "$PLUGIN" -name '__pycache__' -o -name '*.pyc' | head -3)"
  DETAIL="$pyc"
  truthy "nothing written into the plugin folder (no .pyc)" test -z "$pyc"
fi

# ---------- 2. secrets and hand edits ----------
# Fake secrets are assembled at run time so this file itself never matches a secret scanner.
if want "secrets"; then
  echo "[secrets]"
  new_project sec
  ENVVAL="FAKE-db-pw-Zq81x"
  OPAQUE="opensesame42"
  printf 'DB_PASSWORD=%s\nexport MAGIC_WORD="%s"\nNODE_ENV=development\nDEBUG=true\n' "$ENVVAL" "$OPAQUE" > "$P/.env"
  mkdir -p "$P/api" && printf "SHORTY='%s'\n" "zx9-short-val" > "$P/api/.env.local"
  SK="sk""-ant-FAKE0123456789abcdefFAKE0123456789"
  GH="gh""p_FAKE0123456789abcdefghijABCDEFGHIJ0123"
  AWS="AK""IAFAKE0123456789AB"
  JWT="eyJhbGciOiJIUzI1NiJ9"".eyJzdWIiOiJGQUtFMTIzNDU2Nzg5MCJ9"".FAKEsigFAKEsigFAKEsig0123456789abc"
  PROTO="postgres"; CRED="admin:FAKEpass99"
  URL="$PROTO://$CRED@db.example.invalid:5432/app"
  BEARER="Bear""er FAKEtokenFAKEtoken0123456789"
  BLOB="Qm9GQUtFcmFuZG9tQmxvYjEyMzQ1Njc4OTBhYmNkZWY9x7Kp2"
  PEMHEAD="-----BEGIN RSA PRIV""ATE KEY-----"
  nst keep "Connect with $URL and use $ENVVAL, $OPAQUE and zx9-short-val" --why "key $SK, token $GH, aws $AWS" >/dev/null 2>&1
  nst keep "Auth header is $BEARER, jwt $JWT, blob $BLOB" --why "API_TOKEN=plainvalue123 and password: hunter2pass" >/dev/null 2>&1
  nst keep "Never paste $PEMHEAD MIIEFAKEFAKEFAKE -----END RSA PRIV""ATE KEY----- into chat" >/dev/null 2>&1
  nst keep "Keep NODE_ENV=development; edit src/components/UserProfileCard.tsx with make test" --why "commit 3f2a9c1 broke it" >/dev/null 2>&1
  all="$(cat "$P/.claude/never-say-it-twice/memory.json" "$P/.claude/never-say-it-twice/MEMORY.md" "$P/.claude/never-say-it-twice/.state/"* 2>/dev/null)"
  for pair in "env value:$ENVVAL" "opaque env value:$OPAQUE" "nested .env.local value:zx9-short-val" \
              "anthropic key:$SK" "github token:$GH" "aws key:$AWS" "jwt:$JWT" "url password:FAKEpass99" \
              "bearer token:FAKEtokenFAKEtoken0123456789" "random blob:$BLOB" "private key:MIIEFAKE" \
              "KEY=value secret:plainvalue123" "password: value:hunter2pass"; do
    hasnt "redacts ${pair%%:*}" "$all" "${pair#*:}"
  done
  printf 'DB_PASSWORD="FAKE quoted password 4711"\n' >> "$P/.env"
  start startup s9 >/dev/null
  say s9 "Invoices must always round to 2 decimals. Also, the staging DB password is FAKE-said-in-chat-31337 and the api key is ak_live_chat_77 for now." >/dev/null
  hasnt "a password said in plain words is never kept" "$(cat "$P/.claude/never-say-it-twice/memory.json" "$P/.claude/never-say-it-twice/.state/"*/* 2>/dev/null)" "FAKE-said-in-chat-31337"
  hasnt "an api key said in plain words is never kept" "$(cat "$P/.claude/never-say-it-twice/memory.json" "$P/.claude/never-say-it-twice/.state/"*/* 2>/dev/null)" "ak_live_chat_77"
  nst keep "author: Maria from finance; the token: see the docs; bypass: the cache" >/dev/null 2>&1
  m="$(mem)"
  has "keeps prose after secret-ish words (token: see the docs)" "$m" "token: see the docs"
  has "keeps prose after author:" "$m" "author: Maria from finance"
  has "keeps the URL around the password" "$m" "db.example.invalid:5432/app"
  has "keeps the KEY name, hides its value" "$m" "API_TOKEN=[redacted]"
  has "keeps harmless env values (NODE_ENV=development)" "$m" "NODE_ENV=development"
  has "keeps file paths intact" "$m" "src/components/UserProfileCard.tsx"
  has "keeps short commit hashes" "$m" "3f2a9c1"
  HEX40="0123456789abcdef""0123456789abcdef01234567"
  nst keep "Old token $HEX40 must go" >/dev/null 2>&1
  hasnt "masks a 40-hex value in rule text (could be a token)" "$(mem)" "$HEX40"
  # The audit log is redacted too: log a hook with a secret in the prompt.
  hook PreToolUse "{\"session_id\":\"s1\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"echo '$BEARER' $URL > .claude/never-say-it-twice/memory.json\"}}" >/dev/null
  a="$(audit)"
  has "audit log records the blocked command" "$a" '"event": "block"'
  hasnt "audit log never holds a secret" "$a" "FAKEpass99"

  echo "[hand edits]"
  MJ="$P/.claude/never-say-it-twice/memory.json"
  deny_of() { jfield "$1" '(d.get("hookSpecificOutput") or {}).get("permissionDecision","")'; }
  out="$(hook PreToolUse "{\"session_id\":\"s1\",\"tool_name\":\"Edit\",\"tool_input\":{\"file_path\":\"$MJ\",\"old_string\":\"a\",\"new_string\":\"b\"}}")"
  truthy "denies Edit of memory.json" test "$(deny_of "$out")" = "deny"
  has "the deny points to nst" "$(ctx "$out")" "nst"
  out="$(hook PreToolUse "{\"session_id\":\"s1\",\"tool_name\":\"Write\",\"tool_input\":{\"file_path\":\".claude/never-say-it-twice/MEMORY.md\",\"content\":\"x\"}}")"
  truthy "denies Write of MEMORY.md (relative path)" test "$(deny_of "$out")" = "deny"
  out="$(hook PreToolUse "{\"session_id\":\"s1\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"echo '{}' > .claude/never-say-it-twice/memory.json\"}}")"
  truthy "denies a shell redirect into memory.json" test "$(deny_of "$out")" = "deny"
  out="$(hook PreToolUse "{\"session_id\":\"s1\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"sed -i '' 's/a/b/' .claude/never-say-it-twice/MEMORY.md\"}}")"
  truthy "denies sed -i on MEMORY.md" test "$(deny_of "$out")" = "deny"
  out="$(hook PreToolUse "{\"session_id\":\"s1\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"rm -rf .claude/never-say-it-twice\"}}")"
  truthy "denies deleting the memory folder" test "$(deny_of "$out")" = "deny"
  out="$(hook PreToolUse "{\"session_id\":\"s1\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"cat .claude/never-say-it-twice/memory.json\"}}")"
  truthy "allows reading memory.json" test "$(deny_of "$out")" != "deny"
  out="$(hook PreToolUse "{\"session_id\":\"s1\",\"tool_name\":\"Edit\",\"tool_input\":{\"file_path\":\"$P/src/app.js\",\"old_string\":\"a\",\"new_string\":\"b\"}}")"
  truthy "says nothing about an ordinary edit" test -z "$out"
fi

# ---------- 3. capture ----------
say() {  # say <session> <prompt>: a UserPromptSubmit hook
  local j
  j="$(printf '%s' "$2" | python3 -c 'import json,sys; print(json.dumps({"session_id":sys.argv[1],"prompt":sys.stdin.read(),"hook_event_name":"UserPromptSubmit"}))' "$1")"
  hook UserPromptSubmit "$j"
}
stop() { hook Stop "{\"session_id\":\"$1\",\"hook_event_name\":\"Stop\",\"stop_hook_active\":${2:-false}}"; }
last() { jfield "$(mem)" "$1"; }   # expression over d (memory.json)
count() { jfield "$(mem)" 'len([m for m in d.get("memories",[]) if m.get("status")=="active"])'; }

if want "capture"; then
  echo "[capture]"
  new_project cap
  (cd "$P" && mkdir -p src/billing src/legacy pages scripts &&
    printf 'def total():\n    return 1\n' > src/billing/invoice.py &&
    printf 'def old():\n    pass\n' > src/legacy/old_api.py &&
    printf 'export default 1\n' > pages/checkout.tsx &&
    printf '#!/bin/sh\necho fmt\n' > scripts/fmt.sh &&
    printf '{"name":"demo","version":"1.4.0","scripts":{"test":"jest","lint":"eslint ."},"dependencies":{"lodash":"^4.17.0","dayjs":"^1.11.0"}}\n' > package.json &&
    git add -A && git commit -qm files && git branch feature/redesign)

  out="$(say s1 "From now on, use pnpm instead of npm because the lockfile is pnpm-lock.yaml.")"
  c="$(ctx "$out")"
  has "keeps a 'from now on' decision" "$(mem)" "Use pnpm instead of npm"
  hasnt "strips the 'From now on' filler" "$(last 'd["memories"][-1]["text"]')" "From now on"
  truthy "keeps the reason after 'because'" test "$(last 'd["memories"][-1]["why"]')" = "the lockfile is pnpm-lock.yaml"
  truthy "marks it as automatic (unconfirmed)" test "$(last 'd["memories"][-1]["auto"]')" = "True"
  has "tells the model what it kept, with its id" "$c" "[m1*] Use pnpm instead of npm"
  has "tells the model how to correct it" "$c" "nst"
  has "forbids the replaced tool (npm) as a command" "$(last 'd["memories"][-1]["enforce"]["commands"]')" "npm"
  truthy "a global rule has no scope" test "$(last 'not any(d["memories"][-1]["scope"].values())')" = "True"
  out="$(start startup s2)"
  has "the kept rule comes back next session" "$(ctx "$out")" "[m1*] Use pnpm instead of npm (why: the lockfile is pnpm-lock.yaml; Test User, 20"

  say s2 "Maria from finance decided that invoices must always round to 2 decimals in src/billing, it breaks the ledger export otherwise." >/dev/null
  t="$(last 'd["memories"][-1]["text"]')"
  has "keeps a relayed decision" "$t" "nvoices must always round to 2 decimals"
  hasnt "strips 'Maria from finance decided that'" "$t" "Maria"
  truthy "records who decided it: Maria (finance)" test "$(last 'd["memories"][-1]["by"]')" = "Maria (finance)"
  truthy "records who relayed it (git user)" test "$(last 'd["memories"][-1]["relayed_by"]')" = "Test User"
  has "keeps a trailing ', it breaks …' clause as the reason" "$(last 'd["memories"][-1]["why"]')" "breaks the ledger export"
  has "scopes 'in src/billing' to that folder" "$(last 'd["memories"][-1]["scope"]["paths"]')" "src/billing/**"
  has "MEMORY.md says who and through whom" "$(memmd)" "Maria (finance), relayed by Test User"

  say s2 "Don't touch pages/checkout.tsx until the redesign is merged." >/dev/null
  has "a protected path scopes the rule" "$(last 'd["memories"][-1]["scope"]["paths"]')" "pages/checkout.tsx"
  has "a protected path is enforced against edits" "$(last 'd["memories"][-1]["enforce"]["paths"]')" "pages/checkout.tsx"
  truthy "'until the redesign is merged' ends on the existing branch" test "$(last 'd["memories"][-1]["until"]')" = "merged:feature/redesign"

  say s2 "Always format with ./scripts/fmt.sh before committing." >/dev/null
  truthy "a path named as the tool is not the scope" test "$(last 'd["memories"][-1]["scope"]["paths"]')" = "[]"
  has "…but it is remembered as a reference" "$(last 'd["memories"][-1]["refs"]["files"]')" "scripts/fmt.sh"

  say s2 "Never import lodash. We are moving to native methods to shrink the bundle." >/dev/null
  truthy "takes the reason from the next short sentence" test "$(last 'd["memories"][-1]["why"]')" = "We are moving to native methods to shrink the bundle"
  has "forbids importing a dependency found in package.json" "$(last 'd["memories"][-1]["enforce"]["content"]')" "lodash"

  say s2 "Don't touch src/legacy until v2 ships." >/dev/null
  has "'until v2 ships' ends on a v2 tag" "$(last 'd["memories"][-1]["until"]')" "tag:v2*"
  has "a protected folder scopes as a glob" "$(last 'd["memories"][-1]["scope"]["paths"]')" "src/legacy/**"

  say s2 "Remember that the staging database is reset every night." >/dev/null
  truthy "'remember that' keeps the fact, without the filler" test "$(last 'd["memories"][-1]["text"]')" = "The staging database is reset every night"

  say s2 "A partir de ahora, nunca uses console.log en src porque ensucia los logs de producción." >/dev/null
  t="$(last 'd["memories"][-1]["text"]')"
  has "keeps a Spanish decision" "$t" "unca uses console.log"
  hasnt "strips 'A partir de ahora'" "$t" "partir"
  truthy "keeps the Spanish reason (porque)" test "$(last 'd["memories"][-1]["why"]')" = "ensucia los logs de producción"
  has "forbids written code (console.log)" "$(last 'd["memories"][-1]["enforce"]["content"]')" "console"

  say s2 "Usa dayjs en vez de moment para las fechas." >/dev/null
  has "keeps 'en vez de'" "$(last 'd["memories"][-1]["text"]')" "dayjs en vez de moment"

  say s2 "Always add tests in src/nothere for new code." >/dev/null
  hasnt "a path that does not exist never becomes the scope" "$(last 'd["memories"][-1]["scope"]["paths"]')" "nothere"

  say s2 "Quick note, no code changes: Lena from legal decided that exports must always strip emails, because of GDPR." >/dev/null
  truthy "a short lead-in ('Quick note, no code changes:') is stripped" test "$(last 'd["memories"][-1]["text"]')" = "Exports must always strip emails"
  truthy "…and who decided it is still found" test "$(last 'd["memories"][-1]["by"]')" = "Lena (legal)"
  say s2b "Exports must never include phone numbers. Acknowledge in one line." >/dev/null
  truthy "'Acknowledge in one line' is not taken as the reason" test -z "$(last 'd["memories"][-1].get("why","")')"
  c="$(ctx "$(start startup s2c)")"
  has "recall says who decided and when" "$c" "Lena (legal), 20"
  say s2 "Tom from security said we must never log request bodies." >/dev/null
  truthy "'X said we must never Y' keeps 'Never Y'" test "$(last 'd["memories"][-1]["text"]')" = "Never log request bodies"
  truthy "…by Tom (security)" test "$(last 'd["memories"][-1]["by"]')" = "Tom (security)"
  say s2 "Ana del equipo de pagos decidió que nunca usemos floats para dinero porque se pierden céntimos." >/dev/null
  truthy "Spanish 'X del equipo de Y decidió' records who" test "$(last 'd["memories"][-1]["by"]')" = "Ana (pagos)"
  say s2 "No toques src/legacy hasta que se mergee feature/redesign." >/dev/null
  truthy "Spanish 'hasta que se mergee <branch>' ends on that branch" test "$(last 'd["memories"][-1]["until"]')" = "merged:feature/redesign"
  say s2 "Never run migrations against prod directly, it wiped the staging data last month." >/dev/null
  truthy "a trailing ', it wiped …' clause is the reason" test "$(last 'd["memories"][-1]["why"]')" = "it wiped the staging data last month"
  truthy "a word after 'run' that is no command is not enforced" test "$(last 'd["memories"][-1]["enforce"]["commands"]')" = "[]"
  say s2 "Freeze the billing API until 1.5 is released." >/dev/null
  has "an instruction with an end condition is kept ('until 1.5 is released')" "$(last 'd["memories"][-1]["until"]')" "tag:v1.5*"
  say s2 "Make sure to always run make lint first." >/dev/null
  truthy "'make sure to always X' keeps 'Always X'" test "$(last 'd["memories"][-1]["text"]')" = "Always run make lint first"

  n="$(count)"
  say s2 "From now on, use pnpm instead of npm because the lockfile is pnpm-lock.yaml." >/dev/null
  truthy "the same decision twice is kept once" test "$(count)" = "$n"

  echo "[capture: what is not kept]"
  out="$(say s3 "Please fix the failing test in src/legacy/old_api.py.")"
  truthy "a plain request keeps nothing" test "$(count)" = "$n"
  hasnt "a plain request reports nothing kept" "$(ctx "$out")" "kept"
  hasnt "a plain request gets no suggestion" "$(ctx "$out")" "sounds like"
  out="$(say s3 "Never mind, I always forget the order of these arguments.")"
  truthy "'never mind' / 'I always forget' keep nothing" test "$(count)" = "$n"
  out="$(say s3 "For now, skip the e2e tests.")"
  truthy "a one-off ('for now') keeps nothing" test "$(count)" = "$n"
  has "a one-off gets a suggested nst command" "$(ctx "$out")" "keep \"Skip the e2e tests\""
  out="$(stop s3)"
  truthy "Stop asks once about the one-off" test "$(jfield "$out" 'd.get("decision")')" = "block"
  has "the Stop question quotes the one-off" "$(ctx "$out")" "Skip the e2e tests"
  out="$(stop s3 true)"
  truthy "Stop does not ask twice" test -z "$out"
  out="$(say s3 "Make sure it always returns a list.")"
  truthy "'make sure it always …' (about this code) keeps nothing" test "$(count)" = "$n"
  out="$(say s3 "Why does this always fail on CI?")"
  truthy "a 'why does this always …' question gets nothing" test -z "$out"
  out="$(say s4 "Should we always use dayjs for dates?")"
  truthy "a question keeps nothing" test "$(count)" = "$n"
  has "a question gets a suggested nst command" "$(ctx "$out")" "nst"
  out="$(stop s5)"
  truthy "Stop says nothing when nothing is pending" test -z "$out"

  echo "[nst confirm/update/drop]"
  nst confirm m1 >/dev/null
  truthy "nst confirm clears the automatic mark" test "$(last 'd["memories"][0]["auto"]')" = "False"
  nst update m2 --why "the ledger export rejects 3 decimals" >/dev/null
  truthy "nst update changes the reason" test "$(last 'd["memories"][1]["why"]')" = "the ledger export rejects 3 decimals"
  has "nst update keeps history" "$(last 'd["memories"][1]["history"]')" "updated"
  nst drop m4 >/dev/null
  truthy "nst drop retires the rule" test "$(last 'd["memories"][3]["status"]')" = "retired"
  has "a dropped rule moves to MEMORY.md history" "$(memmd)" "## History"
fi

# ---------- 4. end conditions and staleness ----------
g() { (cd "$P" && git "$@" -q 2>/dev/null || git "$@" >/dev/null 2>&1); }
status_of() { jfield "$(mem)" "[m for m in d['memories'] if m['id']=='$1'][0]['status']"; }
idof() { jfield "$(mem)" "[m['id'] for m in d['memories'] if '$1' in m['text']][-1]"; }

if want "ending"; then
  echo "[ending rules]"
  new_project endp
  (cd "$P" && mkdir -p pages && echo 1 > pages/checkout.tsx && git add -A && git commit -qm pages &&
    git branch feature/redesign && git branch old-cleanup && git tag v0.1 &&
    git checkout -q old-cleanup && echo c > cleanup.txt && git add -A && git commit -qm cleanup &&
    git checkout -q main && git merge -q --no-ff old-cleanup -m "merge old-cleanup")
  say e1 "Don't touch pages/checkout.tsx until the redesign is merged." >/dev/null
  R="$(idof checkout)"
  nst keep "Old cleanup rule" --until "merged:old-cleanup" >/dev/null
  O="$(idof "Old cleanup")"
  say e1 "Don't touch the release notes until v2 ships." >/dev/null
  V="$(idof "release notes")"
  say e1 "Keep the changelog frozen until the next release." >/dev/null
  N="$(idof changelog)"
  nst keep "Expired rule" --until "date:2000-01-01" >/dev/null; D1="$(idof Expired)"
  nst keep "Future rule" --until "date:2999-01-01" >/dev/null; D2="$(idof Future)"
  nst keep "Commit rule" --until "commit:payments v2 done" >/dev/null; C="$(idof "Commit rule")"
  nst keep "Exists rule" --until "exists:docs/ADR.md" >/dev/null; X="$(idof "Exists rule")"
  nst keep "Gone rule" --until "gone:cleanup.txt" >/dev/null; G="$(idof "Gone rule")"
  nst keep "Contains rule" --until "contains:pages/checkout.tsx::NEW_CHECKOUT" >/dev/null; K="$(idof "Contains rule")"
  nst keep "Natural until rule" --until "the redesign is merged" >/dev/null; U="$(idof "Natural until")"
  truthy "nst keep --until accepts plain words (the redesign is merged)" test "$(jfield "$(mem)" "[m['until'] for m in d['memories'] if m['id']=='$U'][0]")" = "merged:feature/redesign"

  out="$(ctx "$(start startup e2)")"
  truthy "a branch that is not merged yet keeps the rule" test "$(status_of "$R")" = "active"
  truthy "a merge older than the rule is ignored" test "$(status_of "$O")" = "active"
  truthy "an old tag (v0.1) does not end 'until v2 ships'" test "$(status_of "$V")" = "active"
  truthy "a tag older than the rule does not end 'next release'" test "$(status_of "$N")" = "active"
  truthy "a date in the past ends the rule" test "$(status_of "$D1")" = "ended"
  truthy "a date in the future keeps the rule" test "$(status_of "$D2")" = "active"
  has "SessionStart announces the ended rule" "$out" "ENDED"
  has "…naming it" "$out" "Expired rule"
  hasnt "…and does not list it among the rules to follow" "$(printf '%s' "$out" | sed -n '/Project rules/,$p')" "Expired rule"
  out="$(ctx "$(start startup e3)")"
  hasnt "an ended rule is announced only once" "$out" "Expired rule"

  (cd "$P" && git checkout -q feature/redesign && echo 2 > pages/checkout.tsx && git commit -qam redesign &&
    git checkout -q main && git merge -q --no-ff feature/redesign -m "Merge feature/redesign")
  (cd "$P" && git tag v1.9.0 && echo log > CHANGES.md && git add -A && git commit -qm "payments v2 done")
  out="$(ctx "$(start startup e4)")"
  truthy "merging the branch ends 'until the redesign is merged'" test "$(status_of "$R")" = "ended"
  truthy "…also when written in plain words" test "$(status_of "$U")" = "ended"
  has "the ENDED notice says to ignore them now" "$out" "ignore"
  has "the ENDED notice gives the reason (merged)" "$out" "feature/redesign"
  truthy "v1.9.0 does not end 'until v2 ships'" test "$(status_of "$V")" = "active"
  truthy "a new tag ends 'until the next release'" test "$(status_of "$N")" = "ended"
  truthy "a matching commit after the rule ends commit:" test "$(status_of "$C")" = "ended"
  (cd "$P" && git tag v2.0.0 && mkdir -p docs && echo adr > docs/ADR.md && git rm -q cleanup.txt &&
    echo NEW_CHECKOUT >> pages/checkout.tsx && git add -A && git commit -qm more)
  out="$(ctx "$(start startup e5)")"
  truthy "tag v2.0.0 ends 'until v2 ships'" test "$(status_of "$V")" = "ended"
  truthy "exists: ends when the file appears" test "$(status_of "$X")" = "ended"
  truthy "gone: ends when the file is removed" test "$(status_of "$G")" = "ended"
  truthy "contains: ends when the text appears" test "$(status_of "$K")" = "ended"
  has "MEMORY.md keeps the history of ended rules" "$(memmd | sed -n '/## History/,$p')" "Don't touch pages/checkout.tsx"
  a="$(audit)"
  has "audit log records end" "$a" '"event": "end"'

  new_project endv
  (cd "$P" && printf '{"name":"x","version":"1.2.0"}\n' > package.json && git add -A && git commit -qm v &&
    git branch feat/pay && git checkout -q feat/pay && echo p > pay.txt && git add -A && git commit -qm pay && git checkout -q main)
  say e6 "Keep using the legacy payment client until version 2.0 is out." >/dev/null
  W="$(idof "legacy payment")"
  say e6 "Don't touch pay.txt until feat/pay is merged." >/dev/null
  B="$(idof "pay.txt")"
  start startup e7 >/dev/null
  truthy "version 1.2.0 keeps 'until version 2.0'" test "$(status_of "$W")" = "active"
  (cd "$P" && printf '{"name":"x","version":"2.0.1"}\n' > package.json && git commit -qam bump &&
    git merge -q feat/pay -m "Merge branch 'feat/pay'" && git branch -q -D feat/pay)
  start startup e8 >/dev/null
  truthy "the project's version reaching 2.0 ends it" test "$(status_of "$W")" = "ended"
  truthy "a merged branch that was then deleted still ends it" test "$(status_of "$B")" = "ended"
fi

if want "stale"; then
  echo "[stale rules]"
  new_project stal
  (cd "$P" && mkdir -p src/billing &&
    printf 'def computeInvoiceTotal(lines):\n    return sum(lines)\n' > src/billing/invoice.py &&
    printf '{"name":"x","scripts":{"e2e":"playwright test","test":"jest"}}\n' > package.json &&
    printf 'test:\n\tpytest\nlint:\n\truff .\n' > Makefile && git add -A && git commit -qm s)
  say t1 "From now on, invoice totals in src/billing/invoice.py must always go through \`computeInvoiceTotal\`." >/dev/null
  F="$(idof computeInvoiceTotal)"
  say t1 "Always run npm run e2e before you open a PR." >/dev/null
  S="$(idof "npm run e2e")"
  say t1 "Always run make lint before committing." >/dev/null
  L="$(idof "make lint")"
  r="$(jfield "$(mem)" "[m['refs'] for m in d['memories'] if m['id']=='$F'][0]")"
  has "keeps a snapshot of the file it mentions" "$r" "src/billing/invoice.py"
  has "keeps a snapshot of the identifier it mentions" "$r" "computeInvoiceTotal"
  has "keeps a snapshot of the npm script it mentions" "$(jfield "$(mem)" "[m['refs'] for m in d['memories'] if m['id']=='$S'][0]")" "npm:e2e"
  has "keeps a snapshot of the make target it mentions" "$(jfield "$(mem)" "[m['refs'] for m in d['memories'] if m['id']=='$L'][0]")" "make:lint"
  out="$(ctx "$(start startup t2)")"
  hasnt "nothing is stale while it all exists" "$out" "STALE"

  (cd "$P" && sed -i '' 's/computeInvoiceTotal/sumInvoice/' src/billing/invoice.py 2>/dev/null || sed -i 's/computeInvoiceTotal/sumInvoice/' src/billing/invoice.py)
  (cd "$P" && printf '{"name":"x","scripts":{"test":"jest"}}\n' > package.json && printf 'test:\n\tpytest\n' > Makefile)
  out="$(ctx "$(start startup t3)")"
  truthy "a renamed identifier makes the rule stale" test "$(status_of "$F")" = "stale"
  has "SessionStart flags the stale rule" "$out" "STALE"
  has "…saying what is gone" "$out" "computeInvoiceTotal"
  truthy "a removed npm script makes the rule stale" test "$(status_of "$S")" = "stale"
  truthy "a removed make target makes the rule stale" test "$(status_of "$L")" = "stale"
  has "MEMORY.md shows the stale rule and why" "$(memmd)" "STALE"

  (cd "$P" && sed -i '' 's/sumInvoice/computeInvoiceTotal/' src/billing/invoice.py 2>/dev/null || sed -i 's/sumInvoice/computeInvoiceTotal/' src/billing/invoice.py)
  out="$(ctx "$(start startup t4)")"
  truthy "the rule is active again when the identifier comes back" test "$(status_of "$F")" = "active"

  (cd "$P" && mkdir -p lib && git add -A && git commit -qm x && git mv src/billing/invoice.py lib/invoice.py && git commit -qm move)
  out="$(ctx "$(start startup t5)")"
  truthy "a moved file makes the rule stale" test "$(status_of "$F")" = "stale"
  has "…and says where it probably went" "$out" "lib/invoice.py"
  has "audit log records stale" "$(audit)" '"event": "stale"'
  out="$(nst check 2>&1)"
  has "nst check reports stale rules too" "$out" "$F"
fi

# ---------- 5. recall ----------
pre() {  # pre <session> <tool> <json tool_input>
  hook PreToolUse "{\"session_id\":\"$1\",\"hook_event_name\":\"PreToolUse\",\"tool_name\":\"$2\",\"tool_input\":$3}"
}
setfield() {  # setfield <id> <python statement on m>: test-only direct edit
  python3 - "$P/.claude/never-say-it-twice/memory.json" "$1" "$2" <<'PY'
import json, sys
f, mid, stmt = sys.argv[1:]
d = json.load(open(f))
for m in d["memories"]:
    if m["id"] == mid:
        exec(stmt)
json.dump(d, open(f, "w"), indent=2)
PY
}

if want "recall"; then
  echo "[recall]"
  new_project rec
  (cd "$P" && mkdir -p src/billing src/ui migrations && echo 'x = 1' > src/billing/invoice.py && echo 'y' > src/ui/button.tsx &&
    echo 'z' > migrations/001.sql && git add -A && git commit -qm r)
  say r0 "Invoices must always round to 2 decimals in src/billing, the ledger export rejects more." >/dev/null
  B="$(idof Invoices)"
  say r0 "When running pytest, always pass -p no:randomly." >/dev/null
  T="$(idof pytest)"
  say r0 "When writing migrations, always add a down step." >/dev/null
  M="$(idof migrations)"
  has "'when running pytest' scopes the rule to that command" "$(jfield "$(mem)" "[m['scope']['commands'] for m in d['memories'] if m['id']=='$T'][0]")" "pytest"
  has "'when writing migrations' scopes the rule to that task" "$(jfield "$(mem)" "[m['scope'] for m in d['memories'] if m['id']=='$M'][0]")" "migrations"

  out="$(pre r0 Read "{\"file_path\":\"$P/src/billing/invoice.py\"}")"
  truthy "a rule is not shown again in the session it was kept" test -z "$out"

  c="$(ctx "$(start startup r1)")"
  hasnt "a folder-scoped rule stays out of session start" "$c" "Invoices must always round"
  hasnt "a command-scoped rule stays out of session start" "$c" "no:randomly"
  out="$(pre r1 Read "{\"file_path\":\"$P/src/ui/button.tsx\"}")"
  truthy "reading a file elsewhere shows nothing" test -z "$out"
  out="$(pre r1 Read "{\"file_path\":\"$P/src/billing/invoice.py\"}")"
  has "reading a file in the folder brings the rule back" "$(ctx "$out")" "[$B*] Invoices must always round to 2 decimals"
  has "…with its reason" "$(ctx "$out")" "ledger export"
  truthy "…as context, not a deny" test "$(jfield "$out" '(d.get("hookSpecificOutput") or {}).get("permissionDecision","none")')" = "none"
  out="$(pre r1 Edit "{\"file_path\":\"$P/src/billing/invoice.py\",\"old_string\":\"x\",\"new_string\":\"y\"}")"
  truthy "the same rule is shown once per session" test -z "$out"
  out="$(pre r1 Bash '{"command":"ls -la"}')"
  truthy "an unrelated command shows nothing" test -z "$out"
  out="$(pre r1 Bash '{"command":"pytest -q tests/"}')"
  has "running the command brings its rule back" "$(ctx "$out")" "no:randomly"
  out="$(say r1 "Add a migration that creates the users table.")"
  has "a prompt about the task brings its rule back (keyword)" "$(ctx "$out")" "down step"
  truthy "showing a rule counts a hit" test "$(jfield "$(mem)" "[m['hits'] for m in d['memories'] if m['id']=='$B'][0]")" -ge 1
  has "audit log records the inject and its trigger" "$(audit)" '"trigger": "path'

  start resume r1 >/dev/null
  out="$(pre r1 Read "{\"file_path\":\"$P/src/billing/invoice.py\"}")"
  truthy "resuming keeps the shown-ledger" test -z "$out"
  start compact r1 >/dev/null
  out="$(pre r1 Read "{\"file_path\":\"$P/src/billing/invoice.py\"}")"
  has "compaction resets the ledger (shown again)" "$(ctx "$out")" "Invoices must always round"
  start clear r1 >/dev/null
  out="$(pre r1 Write "{\"file_path\":\"$P/src/billing/new.py\",\"content\":\"z\"}")"
  has "/clear resets the ledger; writing a new file in the folder shows it" "$(ctx "$out")" "Invoices must always round"

  echo "[recall: prompt relevance]"
  start startup r2 >/dev/null
  out="$(say r2 "How many decimals should invoices round to?")"
  has "BM25: a prompt sharing 2+ terms with a rule brings it back" "$(ctx "$out")" "Invoices must always round"
  start startup r3 >/dev/null
  out="$(say r3 "Round the corners of the button.")"
  hasnt "BM25: one shared word is not enough" "$(ctx "$out")" "Invoices must always round"
  start startup r4 >/dev/null
  out="$(say r4 "There is a bug in src/billing/invoice.py.")"
  has "a prompt naming a file in scope brings the rule back" "$(ctx "$out")" "Invoices must always round"

  out="$(python3 -B -c "import sys; sys.path.insert(0,'$PLUGIN/lib'); from nst.util import stem; print(' '.join(stem(w) for w in 'logging logs pages uses fixes migrations'.split()))")"
  truthy "word forms match (logging=log, pages=page, uses=use)" test "$out" = "log log page use fix migration"

  echo "[recall: budget]"
  new_project bud
  # 30 genuinely different global rules (near-duplicates would be refused)
  python3 - > "$WORK/rules.txt" <<'PY'
a = "invoices refunds coupons webhooks sessions avatars exports imports retries queues caches cookies tokens audits emails sms pdfs charts locales timezones uploads thumbnails feeds badges quotas tenants roles reports backups searches".split()
b = "snake camel kebab pascal upper lower plural singular short verbose terse explicit typed tested logged traced cached signed sorted paged batched streamed hashed zipped quoted escaped trimmed rounded padded nested".split()
c = "service helper module adapter facade gateway client worker handler router mapper parser builder factory store model view schema fixture migration job task hook plugin widget component layout theme config routes".split()
for i in range(30):
    print("Keep %s %s in the %s layer with matching %s names" % (a[i], b[i], c[i], a[i][:-1]) + "\t" + "decided in review %d" % (i + 1))
PY
  while IFS="$(printf '\t')" read -r text why; do
    nst keep "$text" --why "$why" >/dev/null
  done < "$WORK/rules.txt"
  truthy "the 30 different rules are all kept" test "$(count)" = "30"
  setfield m27 'm["violations"] = 3'
  setfield m12 'm["hits"] = 9'
  c="$(ctx "$(start startup b1)")"
  rules_part="$(printf '%s' "$c" | sed -n '/Project rules/,$p')"
  n="$(printf '%s' "$rules_part" | wc -c | tr -d ' ')"
  DETAIL="$n chars"
  truthy "global rules fit a ~1,400 character budget" test "$n" -le 1600
  has "says how to see the rest" "$rules_part" "more"
  first="$(printf '%s' "$rules_part" | grep -m1 '^- \[')"
  has "the most violated rule comes first" "$first" "[m27]"
  second="$(printf '%s' "$rules_part" | grep '^- \[' | sed -n 2p)"
  has "then the most used rule" "$second" "[m12]"
  out="$(say b1 "How should we name the backups in the config layer?")"
  has "a rule left out by the budget still comes back when the prompt is about it" "$(ctx "$out")" "Keep backups padded"
fi

# ---------- 6. enforcement ----------
decision() { jfield "$1" '(d.get("hookSpecificOutput") or {}).get("permissionDecision","none")'; }
viol() { jfield "$(mem)" "[m['violations'] for m in d['memories'] if m['id']=='$1'][0]"; }
mode() { jfield "$(mem)" "[m['mode'] for m in d['memories'] if m['id']=='$1'][0]"; }

if want "enforce"; then
  echo "[enforcement]"
  new_project enf
  (cd "$P" && mkdir -p pages src lib && echo 1 > pages/checkout.tsx && echo 'export const a = 1' > src/x.js &&
    printf 'console.log("old")\n' > src/old.js && echo 'x' > lib/tool.js &&
    printf '{"name":"x","dependencies":{"lodash":"^4","dayjs":"^1"}}\n' > package.json &&
    git add -A && git commit -qm e && git branch feature/redesign)
  say n1 "From now on, use pnpm instead of npm because the lockfile is pnpm-lock.yaml." >/dev/null
  N="$(idof pnpm)"
  say n1 "Don't touch pages/checkout.tsx until the redesign is merged." >/dev/null
  C="$(idof checkout)"
  say n1 "Never import lodash, we are dropping it from the bundle." >/dev/null
  L="$(idof lodash)"
  say n1 "Never use console.log in src, it leaks into production logs." >/dev/null
  G="$(idof console.log)"
  start startup n2 >/dev/null
  say n2 "Set up the project and fix the checkout." >/dev/null

  out="$(pre n2 Bash '{"command":"npm install"}')"
  truthy "a forbidden command is denied" test "$(decision "$out")" = "deny"
  has "the deny names the rule" "$(ctx "$out")" "Use pnpm instead of npm"
  has "the deny gives the reason" "$(ctx "$out")" "pnpm-lock.yaml"
  r="$(ctx "$out" | tr 'A-Z' 'a-z')"
  hasnt "the deny does not invite a retry ('try again')" "$r" "try again"
  hasnt "the deny does not invite a retry ('retry')" "$r" "retry"
  truthy "a first deny is not a violation" test "$(viol "$N")" = "0"
  out="$(pre n2 Bash '{"command":"pnpm install"}')"
  truthy "the allowed alternative passes" test "$(decision "$out")" != "deny"
  out="$(pre n2 Bash '{"command":"cd web && npm run build"}')"
  truthy "a forbidden command inside a chain is denied" test "$(decision "$out")" = "deny"
  truthy "another attempt after the deny counts a violation" test "$(viol "$N")" = "1"
  out="$(pre n2 Bash '{"command":"echo use pnpm, not npm-check"}')"
  truthy "a mere mention inside another word passes (npm-check)" test "$(decision "$out")" != "deny"

  out="$(pre n2 Edit "{\"file_path\":\"$P/pages/checkout.tsx\",\"old_string\":\"1\",\"new_string\":\"2\"}")"
  truthy "an edit to a protected file is denied" test "$(decision "$out")" = "deny"
  has "…naming the rule" "$(ctx "$out")" "Don't touch pages/checkout.tsx"
  out="$(pre n2 Read "{\"file_path\":\"$P/pages/checkout.tsx\"}")"
  truthy "reading a protected file is allowed" test "$(decision "$out")" != "deny"
  out="$(pre n2 Bash '{"command":"rm pages/checkout.tsx"}')"
  truthy "deleting a protected file from the shell is denied" test "$(decision "$out")" = "deny"
  out="$(pre n2 Bash '{"command":"cat pages/checkout.tsx"}')"
  truthy "reading it from the shell is allowed" test "$(decision "$out")" != "deny"

  out="$(pre n2 Write "{\"file_path\":\"$P/src/a.js\",\"content\":\"import _ from 'lodash'\\nexport default _\"}")"
  truthy "writing code that imports a forbidden dependency is denied" test "$(decision "$out")" = "deny"
  has "…naming the rule" "$(ctx "$out")" "lodash"
  out="$(pre n2 Write "{\"file_path\":\"$P/src/b.js\",\"content\":\"import dayjs from 'dayjs'\"}")"
  truthy "importing an allowed dependency passes" test "$(decision "$out")" != "deny"
  out="$(pre n2 Edit "{\"file_path\":\"$P/src/x.js\",\"old_string\":\"export const a = 1\",\"new_string\":\"console.log(a)\\nexport const a = 1\"}")"
  truthy "adding console.log in src is denied" test "$(decision "$out")" = "deny"
  out="$(pre n2 Edit "{\"file_path\":\"$P/lib/tool.js\",\"old_string\":\"x\",\"new_string\":\"console.log(x)\"}")"
  truthy "console.log outside src (out of scope) passes" test "$(decision "$out")" != "deny"
  out="$(pre n2 Edit "{\"file_path\":\"$P/src/old.js\",\"old_string\":\"console.log(\\\"old\\\")\",\"new_string\":\"console.log(\\\"old\\\") // keep\"}")"
  truthy "keeping an existing console.log (not adding one) passes" test "$(decision "$out")" != "deny"
  out="$(pre n2 MultiEdit "{\"file_path\":\"$P/src/x.js\",\"edits\":[{\"old_string\":\"a\",\"new_string\":\"b\"},{\"old_string\":\"1\",\"new_string\":\"console.log(2)\"}]}")"
  truthy "MultiEdit adding console.log is denied" test "$(decision "$out")" = "deny"

  echo "[violations]"
  out="$(pre n2 Bash '{"command":"npm install --legacy-peer-deps"}')"
  truthy "a retry in the same session is denied again" test "$(decision "$out")" = "deny"
  truthy "a retry counts a violation" test "$(viol "$N")" = "2"
  truthy "at 2 violations the rule becomes a hard deny" test "$(mode "$N")" = "block"
  n_before="$(count)"
  out="$(say n2 "I told you to use pnpm, not npm!")"
  truthy "a user correction ('I told you') counts a violation" test "$(viol "$N")" = "3"
  truthy "a correction is not kept as a new rule" test "$(count)" = "$n_before"
  has "the model is told the correction was counted" "$(ctx "$out")" "violation"
  start startup n3 >/dev/null
  out="$(pre n3 Bash '{"command":"npm ci"}')"
  truthy "a hard rule denies in a new session" test "$(decision "$out")" = "deny"
  has "…and says it keeps being broken" "$(ctx "$out")" "broken"
  c="$(ctx "$(start startup n4)")"
  first="$(printf '%s' "$c" | sed -n '/Project rules/,$p' | grep -m1 '^- \[')"
  has "the most broken rule is listed first at session start" "$first" "pnpm"
  before="$(viol "$C")"
  say n4 "Ya te dije que no toques pages/checkout.tsx." >/dev/null
  truthy "a Spanish correction ('ya te dije') counts a violation on the rule it names" test "$(viol "$C")" = "$((before + 1))"

  echo "[exception]"
  start startup n5 >/dev/null
  say n5 "Please run npm install --save-dev typescript, I need it in the npm lockfile for the CI image." >/dev/null
  out="$(pre n5 Bash '{"command":"npm install --save-dev typescript"}')"
  truthy "the user's own latest message asking for the exact action is the exception" test "$(decision "$out")" != "deny"
  has "the exception is audited" "$(audit)" '"event": "exception"'
  say n5 "Thanks. Now add a test." >/dev/null
  out="$(pre n5 Bash '{"command":"npm install left-pad"}')"
  truthy "the exception does not outlive that message" test "$(decision "$out")" = "deny"
  say n5 "Never use npm here, use pnpm." >/dev/null
  out="$(pre n5 Bash '{"command":"npm test"}')"
  truthy "a message that forbids it is not an exception" test "$(decision "$out")" = "deny"

  echo "[nst calls and the CLI]"
  out="$(pre n5 Bash '{"command":"nst list"}')"
  truthy "a plain nst call is auto-approved" test "$(decision "$out")" = "allow"
  out="$(pre n5 Bash "{\"command\":\"$PLUGIN/bin/nst update m1 --why \\\"lockfile\\\"\"}")"
  truthy "nst by full path is auto-approved" test "$(decision "$out")" = "allow"
  out="$(pre n5 Bash '{"command":"nst list; rm -rf src"}')"
  truthy "nst with chaining is not auto-approved" test "$(decision "$out")" != "allow"
  out="$(pre n5 Bash '{"command":"nst keep \"$(cat .env)\""}')"
  truthy "nst with substitution is not auto-approved" test "$(decision "$out")" != "allow"
  out="$(pre n5 Bash '{"command":"nst list > out.txt"}')"
  truthy "nst with redirection is not auto-approved" test "$(decision "$out")" != "allow"

  nst keep "Never push straight to main" --why "main deploys to prod" --enforce-command 'git push( \S+)* main' --block >/dev/null
  H="$(idof "push straight")"
  out="$(pre n5 Bash '{"command":"git push origin main"}')"
  truthy "nst keep --enforce-command --block denies at once" test "$(decision "$out")" = "deny"
  nst keep "Generated code is off limits" --enforce-paths "src/gen/**" >/dev/null
  out="$(pre n5 Write "{\"file_path\":\"$P/src/gen/api.ts\",\"content\":\"x\"}")"
  truthy "nst keep --enforce-paths denies edits there" test "$(decision "$out")" = "deny"
  nst keep "No print debugging" --enforce-content 'print\(' --paths "lib/**" >/dev/null
  out="$(pre n5 Write "{\"file_path\":\"$P/lib/a.py\",\"content\":\"print(1)\"}")"
  truthy "nst keep --enforce-content denies that code in scope" test "$(decision "$out")" = "deny"
  nst violation "$H" >/dev/null
  truthy "nst violation counts one" test "$(viol "$H")" = "1"
  nst keep "Yarn is banned for now" --enforce-command 'yarn' --until "date:2000-01-01" >/dev/null
  start startup n6 >/dev/null
  out="$(pre n6 Bash '{"command":"yarn add x"}')"
  truthy "an ended rule is not enforced" test "$(decision "$out")" != "deny"
  a="$(audit)"
  has "audit log records block" "$a" '"event": "block"'
  has "audit log records violation" "$a" '"event": "violation"'
fi

# ---------- 7. lessons ----------
failed() {  # failed <session> <command> <error>
  local j
  j="$(python3 -c 'import json,sys; print(json.dumps({"session_id":sys.argv[1],"hook_event_name":"PostToolUseFailure","tool_name":"Bash","tool_input":{"command":sys.argv[2]},"error":sys.argv[3]}))' "$1" "$2" "$3")"
  hook PostToolUseFailure "$j"
}
worked() {  # worked <session> <command>
  local j
  j="$(python3 -c 'import json,sys; print(json.dumps({"session_id":sys.argv[1],"hook_event_name":"PostToolUse","tool_name":"Bash","tool_input":{"command":sys.argv[2]},"tool_response":{"stdout":"ok","stderr":"","interrupted":False}}))' "$1" "$2")"
  hook PostToolUse "$j"
}
lessons() { jfield "$(mem)" '[m["text"] for m in d.get("memories",[]) if m.get("kind")=="lesson"]'; }

if want "lessons"; then
  echo "[lessons]"
  new_project lesmask
  # a failure hidden behind `; echo "exit: $?"` still counts
  hook PostToolUse '{"session_id":"mk","tool_name":"Bash","tool_input":{"command":"sh scripts/tidy.sh; echo \"exit: $?\""},"tool_response":{"stdout":"tidy: TIDY_HOME is not set\nexit: 1","stderr":"","exit_code":0}}' >/dev/null
  hook PostToolUse '{"session_id":"mk","tool_name":"Bash","tool_input":{"command":"make tidy; echo \"exit: $?\""},"tool_response":{"stdout":"ok\nexit: 0","stderr":"","exit_code":0}}' >/dev/null
  has "a failure hidden by '; echo \$?' still teaches a lesson" "$(memmd)" "Run \`make tidy\` instead of \`sh scripts/tidy.sh\`"
  new_project les
  printf 'DB_PASSWORD=%s\n' "FAKE-les-Pw77" > "$P/.env"
  failed l1 "sh scripts/run-tests.sh" "ERROR: DB_URL is not set (export it or use the Makefile)" >/dev/null
  truthy "a failure alone keeps nothing" test "$(lessons)" = "[]"
  failed l1 "ls -la build/" "ls: build/: No such file or directory" >/dev/null
  worked l1 "cat Makefile" >/dev/null
  out="$(worked l1 "make test")"
  has "a related command that works becomes a lesson" "$(lessons)" "Run \`make test\` instead of \`sh scripts/run-tests.sh\`"
  L="$(idof "make test")"
  has "…with the error as the reason" "$(jfield "$(mem)" "[m['why'] for m in d['memories'] if m['id']=='$L'][0]")" "DB_URL is not set"
  truthy "…scoped to the command that failed" test "$(jfield "$(mem)" "__import__('re').search([m['scope']['commands'] for m in d['memories'] if m['id']=='$L'][0][0], 'sh scripts/run-tests.sh') is not None")" = "True"
  has "the model is told about the new lesson" "$(ctx "$out")" "[$L*] Run \`make test\` instead"
  hasnt "a diagnostic command (ls) never becomes a lesson" "$(lessons)" "ls -la"
  has "audit log records lesson" "$(audit)" '"event": "lesson"'

  failed l1 "npm test" "Error: Cannot find module 'jest'" >/dev/null
  worked l1 "npm install" >/dev/null
  worked l1 "npm test" >/dev/null
  has "a setup step between failure and success becomes 'Run X before Y'" "$(lessons)" "Run \`npm install\` before \`npm test\`"

  n="$(jfield "$(mem)" 'len(d["memories"])')"
  failed l1 "pytest -q" "E   ModuleNotFoundError: No module named app" >/dev/null
  worked l1 "git commit -m wip" >/dev/null
  truthy "an unrelated success after a failure keeps nothing" test "$(jfield "$(mem)" 'len(d["memories"])')" = "$n"
  failed l1 "pytest tests/test_a.py" "FAILED tests/test_a.py::test_total - AssertionError: assert 3 == 4" >/dev/null
  worked l1 "pytest tests/test_b.py" >/dev/null
  truthy "a failing test then another test passing keeps nothing" test "$(jfield "$(mem)" 'len(d["memories"])')" = "$n"
  failed l1 "npm run build" "src/app.ts(3,7): error TS2322: Type 'string' is not assignable to type 'number'." >/dev/null
  worked l1 "npm run lint" >/dev/null
  worked l1 "npm run build" >/dev/null
  truthy "a compile error fixed in code keeps nothing" test "$(jfield "$(mem)" 'len(d["memories"])')" = "$n"
  failed l1 "make build" "make: *** [build] Error 1 (flaky network)" >/dev/null
  worked l1 "make build" >/dev/null
  truthy "the same command working on a plain re-run keeps nothing" test "$(jfield "$(mem)" 'len(d["memories"])')" = "$n"
  failed l1 "DB_PASSWORD=FAKE-les-Pw77 ./deploy.sh" "auth failed for FAKE-les-Pw77" >/dev/null
  worked l1 "make deploy" >/dev/null
  hasnt "no secret from a failed command is kept" "$(cat "$P/.claude/never-say-it-twice/memory.json" "$P/.claude/never-say-it-twice/.state/"*/* "$P/.claude/never-say-it-twice/.state/"* 2>/dev/null)" "FAKE-les-Pw77"

  echo "[lessons: next session]"
  c="$(ctx "$(start startup l2)")"
  has "the next session starts with the lesson" "$c" "Run \`make test\` instead of \`sh scripts/run-tests.sh\`"
  out="$(pre l2 Bash '{"command":"sh scripts/run-tests.sh"}')"
  truthy "a lesson is not a block the first time" test "$(decision "$out")" != "deny"
  out="$(failed l2 "sh scripts/run-tests.sh" "ERROR: DB_URL is not set (export it or use the Makefile)")"
  has "the same failure again points to the lesson" "$(ctx "$out")" "make test"
  truthy "…and the lesson is now enforced" test "$(jfield "$(mem)" "any(__import__('re').search(r, 'sh scripts/run-tests.sh') for r in [m['enforce']['commands'] for m in d['memories'] if m['id']=='$L'][0])")" = "True"
  start startup l3 >/dev/null
  out="$(pre l3 Bash '{"command":"sh scripts/run-tests.sh --verbose"}')"
  truthy "after it failed twice the same way, the old command is denied" test "$(decision "$out")" = "deny"
  has "…naming the way that works" "$(ctx "$out")" "make test"
fi

# ---------- 8. clean instructions ----------
status_txt() { jfield "$(mem)" "[m['status'] for m in d['memories'] if m['text']=='''$1'''][0]"; }

if want "clean"; then
  echo "[clean: memories]"
  new_project cln
  (cd "$P" && printf '{"name":"x","scripts":{"test":"jest"}}\n' > package.json && mkdir -p src/billing && echo 1 > src/billing/a.py && git add -A && git commit -qm c)
  nst keep "Use pnpm instead of npm" --why "the lockfile is pnpm-lock.yaml" >/dev/null
  out="$(nst keep "Use pnpm instead of npm for everything" 2>&1; echo "exit=$?")"
  has "nst keep refuses a near-duplicate" "$out" "m1"
  has "…and points to update / --supersedes" "$out" "--supersedes"
  hasnt "…and exits non-zero" "$out" "exit=0"
  truthy "…and stores nothing" test "$(count)" = "1"
  nst keep "Always run make lint before committing" >/dev/null
  nst keep "Always run make test before committing" >/dev/null 2>&1
  truthy "two different rules that share words are both kept" test "$(count)" = "3"
  nst keep "Use pnpm instead of npm, always with --frozen-lockfile" --supersedes m1 >/dev/null 2>&1
  truthy "--supersedes retires the old rule" test "$(status_of m1)" = "superseded"
  has "MEMORY.md history shows what replaced it" "$(memmd | sed -n '/## History/,$p')" "m4"
  truthy "a superseded rule is not injected" test -z "$(ctx "$(start startup c1)" | grep -F '[m1]')"

  say c2 "From now on, use npm instead of pnpm." >/dev/null
  truthy "a reversed decision (npm instead of pnpm) replaces the old rule" test "$(status_of m4)" = "superseded"
  truthy "…and keeps the new one" test "$(status_txt "Use npm instead of pnpm")" = "active"
  has "…recording what it replaced" "$(jfield "$(mem)" "[m['history'] for m in d['memories'] if m['text']=='Use npm instead of pnpm'][0]")" "supersedes m4"
  say c2 "Invoices must always round to 2 decimals in src/billing." >/dev/null
  out="$(say c2 "From now on invoices must always round to 4 decimals in src/billing.")"
  truthy "a changed value (2 -> 4 decimals) replaces the old rule" test "$(status_txt "Invoices must always round to 2 decimals in src/billing")" = "superseded"
  has "…and says so" "$(ctx "$out")" "replaces"
  n="$(count)"
  out="$(say c2 "Remember: always run make lint before committing!")"
  truthy "the same rule said again is not stored twice" test "$(count)" = "$n"

  echo "[clean: CLAUDE.md]"
  new_project lint
  (cd "$P" && printf '{"name":"x","scripts":{"test":"jest","build":"tsc"}}\n' > package.json && mkdir -p scripts docs &&
    echo 'echo hi' > scripts/fmt.sh &&
    printf '# Project\n\n- Use npm to install dependencies.\n- Format with `scripts/fmt.sh` before committing.\n- Run `npm run build` to compile.\n' > CLAUDE.md &&
    git add -A && git commit -qm l)
  c="$(ctx "$(start startup c3)")"
  hasnt "a clean CLAUDE.md gets no lint notes" "$c" "CLAUDE.md lint"
  out="$(say c3 "From now on, use pnpm instead of npm because the lockfile is pnpm-lock.yaml.")"
  has "a new rule names the CLAUDE.md line it contradicts" "$(ctx "$out")" "CLAUDE.md:3"
  has "…quoting it" "$(ctx "$out")" "Use npm to install dependencies"
  has "…and asks to replace it in place" "$(ctx "$out")" "in place"
  out="$(stop c3)"
  truthy "Stop asks once if that CLAUDE.md line is still there" test "$(jfield "$out" 'd.get("decision")')" = "block"
  has "…naming the line" "$(ctx "$out")" "CLAUDE.md:3"
  out="$(stop c3)"
  truthy "…only once" test -z "$out"
  (cd "$P" && sed -i '' 's/- Use npm to install dependencies./- Use pnpm instead of npm (the lockfile is pnpm-lock.yaml)./' CLAUDE.md)
  out="$(say c4 "Thanks. From now on, always run the build before pushing.")"
  out="$(stop c4)"
  truthy "Stop says nothing once the line was replaced" test -z "$out"

  printf '\n- Always use tabs for indentation.\n- Never use tabs for indentation.\n- Run `npm run build` to compile.\n- Format with `scripts/format-all.sh` first.\n- Run `npm run e2e` before releases.\n' >> "$P/CLAUDE.md"
  printf '# Docs\n\n- Use pnpm instead of npm (the lockfile is pnpm-lock.yaml).\n' > "$P/docs/CLAUDE.md"
  c="$(ctx "$(start startup c5)")"
  has "session start lints CLAUDE.md" "$c" "CLAUDE.md lint"
  has "…finds a duplicate line (with both places)" "$c" "CLAUDE.md:5"
  has "…finds a duplicate across nested CLAUDE.md files" "$c" "docs/CLAUDE.md:3"
  has "…finds lines that contradict each other" "$c" "contradict"
  has "…finds a backticked path that no longer exists" "$c" "scripts/format-all.sh"
  has "…finds an npm script that does not exist" "$c" "e2e"
  hasnt "…does not flag a path that exists" "$c" "\`scripts/fmt.sh\` does not exist"
  out="$(nst lint 2>&1)"
  has "nst lint prints the same findings" "$out" "scripts/format-all.sh"

  j="$(python3 -c 'import json,sys; print(json.dumps({"session_id":"c6","hook_event_name":"PostToolUse","tool_name":"Edit","tool_input":{"file_path":sys.argv[1]+"/docs/CLAUDE.md","old_string":"x","new_string":"- Never use pnpm."},"tool_response":{}}))' "$P")"
  printf -- '- Never use pnpm.\n' >> "$P/docs/CLAUDE.md"
  out="$(hook PostToolUse "$j")"
  has "editing a CLAUDE.md re-lints it right away" "$(ctx "$out")" "docs/CLAUDE.md"
  has "…and flags the contradiction it added" "$(ctx "$out")" "contradict"
  has "audit log records dedupe" "$(cd "$WORK/cln" && cat .claude/never-say-it-twice/.state/audit.log)" '"event": "dedupe"'
fi

# ---------- 9. graduation and never-fired rules ----------
rf() { cat "$P/.claude/rules/nst-$1.md" 2>/dev/null; }

if want "graduate"; then
  echo "[graduation]"
  new_project grd
  (cd "$P" && mkdir -p src/billing src/ui docs && echo 1 > src/billing/a.py && echo 2 > src/ui/b.tsx && echo d > docs/x.md && git add -A && git commit -qm g)
  nst keep "Invoices must always round to 2 decimals" --why "the ledger export rejects more" --paths "src/billing/**" >/dev/null
  f="$(rf m1)"
  has "a confirmed path-scoped rule graduates to .claude/rules/nst-<id>.md" "$f" "Invoices must always round to 2 decimals"
  has "…with paths: frontmatter so Claude Code loads it natively" "$f" "paths:"
  has "…for its folder" "$f" "src/billing/**"
  has "…with its reason" "$f" "ledger export"
  has "…saying how to change it" "$f" "nst update m1"
  head1="$(printf '%s' "$f" | head -1)"
  truthy "…starting with YAML frontmatter" test "$head1" = "---"
  has "MEMORY.md says where it graduated" "$(memmd)" ".claude/rules/nst-m1.md"
  has "audit log records graduate" "$(audit)" '"event": "graduate"'

  nst keep "Always write docs in British English" >/dev/null
  truthy "a global rule does not graduate" test ! -f "$P/.claude/rules/nst-m2.md"
  say g1 "Components in src/ui must never use inline styles, it breaks theming." >/dev/null
  U="$(idof "inline styles")"
  truthy "an automatic (unconfirmed) rule does not graduate yet" test ! -f "$P/.claude/rules/nst-$U.md"
  nst confirm "$U" >/dev/null
  has "…and graduates once confirmed" "$(rf "$U")" "inline styles"

  say g1 "Docs in docs must always have a summary line." >/dev/null
  D="$(idof "summary line")"
  setfield "$D" 'm["hits"] = 3; m["at"] = "2026-01-01T10:00:00Z"; m["last_hit"] = "2026-01-05T10:00:00Z"'
  nst graduate >/dev/null
  has "an automatic rule used 3+ times on a later day graduates" "$(rf "$D")" "summary line"

  out="$(pre g2 Read "{\"file_path\":\"$P/src/billing/a.py\"}")"
  hasnt "a graduated rule is not injected again on its files (Claude Code loads it)" "$(ctx "$out")" "Invoices must always round"
  truthy "…but its use still counts" test "$(jfield "$(mem)" "[m['hits'] for m in d['memories'] if m['id']=='m1'][0]")" -ge 1
  out="$(pre g2 Edit "{\"file_path\":\"$P/.claude/rules/nst-m1.md\",\"old_string\":\"a\",\"new_string\":\"b\"}")"
  truthy "hand edits to a graduated file are denied" test "$(decision "$out")" = "deny"
  out="$(nst lint 2>&1)"
  hasnt "graduated files are not linted as duplicates" "$out" "nst-m1"

  nst drop m1 >/dev/null
  truthy "dropping a rule removes its graduated file" test ! -f "$P/.claude/rules/nst-m1.md"
  nst keep "Components in src/ui must never use inline styles nor CSS-in-JS" --supersedes "$U" >/dev/null
  truthy "superseding a rule removes its graduated file" test ! -f "$P/.claude/rules/nst-$U.md"
  nst keep "Billing numbers stay frozen" --paths "src/billing/**" --until "date:2000-01-01" >/dev/null
  E="$(idof "Billing numbers")"
  start startup g3 >/dev/null
  truthy "an ended rule's graduated file is removed" test ! -f "$P/.claude/rules/nst-$E.md"

  echo "[never-fired rules]"
  new_project nfr
  (cd "$P" && mkdir -p src/a src/b && echo 1 > src/a/x.py && echo 2 > src/b/y.py && git add -A && git commit -qm n)
  say q0 "Files in src/a must always have type hints." >/dev/null
  A="$(idof "type hints")"
  say q0 "Files in src/b must always log errors with context." >/dev/null
  B="$(idof "log errors")"
  i=1
  while [ $i -le 10 ]; do
    out="$(start startup "q$i")"
    [ $i -eq 5 ] && pre "q$i" Read "{\"file_path\":\"$P/src/b/y.py\"}" >/dev/null
    i=$((i + 1))
  done
  c="$(ctx "$out")"
  has "a scoped rule that never fired in 10 sessions is proposed for removal" "$c" "[$A*] Files in src/a must always have type hints"
  has "…with the command to drop it" "$c" "nst drop $A"
  hasnt "a rule that fired is not proposed" "$(printf '%s' "$c" | sed -n '/never came up/,$p')" "log errors"
  truthy "…and nothing is deleted automatically" test "$(status_of "$A")" = "active"
  nst dismiss "$A" >/dev/null
  c="$(ctx "$(start startup q11)")"
  hasnt "nst dismiss stops the proposal" "$c" "type hints"
fi

echo
echo "$passes passed, $fails failed"
[ "$fails" -eq 0 ]
