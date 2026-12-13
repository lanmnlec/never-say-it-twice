#!/usr/bin/env bash
# tests/eval-models.sh: real `claude -p` sessions (haiku and sonnet) in throwaway demo repos, N tries per model,
# one PASS/FAIL per check, logs kept in tests/eval-results/<time>/logs (gitignored).
#
#   tests/eval-models.sh                         # haiku + sonnet, 3 tries, all six jobs
#   tests/eval-models.sh --models haiku --tries 1 --jobs 4,6
#
# Uses Claude on the account `claude` is signed in with. Stops with a clear message if it is not signed in.
# Each session runs like ./try-plugin does: only this plugin, --setting-sources project,local, auto memory off.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$here/eval_models.py" "$@"
