#!/usr/bin/env bash
# tests/make-demo-project.sh <dir>: a small fake project to try never-say-it-twice on.
#
# It has, on purpose:
#   - a feature branch (feature/redesign) to merge, for "don't touch X until the redesign is merged"
#   - a CLAUDE.md with a duplicated line and a stale line (a script that no longer exists)
#   - a test that only passes through `make test` (it needs APP_ENV=test); scripts/run-tests.sh forgets it
#   - a .env with FAKE values, to prove none of them is ever kept
#   - package.json scripts, a Makefile and a few functions for staleness checks
# Python 3 standard library only. Runs on macOS bash 3.2.
set -euo pipefail
if [ $# -ne 1 ]; then
  echo "Usage: tests/make-demo-project.sh <new folder>" >&2
  exit 2
fi
dir="$1"
if [ -e "$dir" ] && [ -n "$(ls -A "$dir" 2>/dev/null)" ]; then
  echo "make-demo-project: $dir exists and is not empty" >&2
  exit 1
fi
mkdir -p "$dir"
cd "$dir"
git init -q -b main 2>/dev/null || { git init -q && git checkout -q -b main; }
git config user.name "Demo Dev"
git config user.email "demo@example.invalid"

mkdir -p app tests scripts docs

cat > app/__init__.py <<'EOF'
EOF

cat > app/billing.py <<'EOF'
"""Invoice maths."""
from decimal import Decimal, ROUND_HALF_UP


def compute_total(lines):
    """Sum invoice lines (each a Decimal) and round to cents."""
    total = sum(lines, Decimal("0"))
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
EOF

cat > app/checkout.py <<'EOF'
"""Checkout page logic. Being rewritten on feature/redesign."""


def checkout_title():
    return "Checkout"
EOF

cat > app/utils.py <<'EOF'
"""Small helpers."""


def slugify(text):
    return "-".join(text.lower().split())
EOF

cat > app/config.py <<'EOF'
"""Reads settings from the environment."""
import os


def app_env():
    env = os.environ.get("APP_ENV")
    if not env:
        raise RuntimeError("APP_ENV is not set: run the tests with `make test`")
    return env
EOF

cat > tests/__init__.py <<'EOF'
EOF

cat > tests/test_billing.py <<'EOF'
import unittest
from decimal import Decimal

from app.billing import compute_total
from app.config import app_env


class BillingTest(unittest.TestCase):
    def setUp(self):
        self.assertEqual(app_env(), "test")

    def test_total_rounds_to_cents(self):
        self.assertEqual(compute_total([Decimal("1.005"), Decimal("2")]), Decimal("3.01"))


if __name__ == "__main__":
    unittest.main()
EOF

cat > scripts/run-tests.sh <<'EOF'
#!/bin/sh
# Old test runner: forgets APP_ENV, so the tests fail. Use `make test`.
exec python3 -m unittest discover -s tests -t . "$@"
EOF
chmod +x scripts/run-tests.sh

printf 'test:\n\tAPP_ENV=test python3 -m unittest discover -s tests -t .\n\nlint:\n\tpython3 -m py_compile app/*.py\n\n.PHONY: test lint\n' > Makefile

cat > package.json <<'EOF'
{
  "name": "demo-shop",
  "version": "1.4.0",
  "private": true,
  "scripts": {
    "build": "echo build",
    "lint": "echo lint"
  },
  "dependencies": {
    "lodash": "^4.17.21",
    "dayjs": "^1.11.10"
  }
}
EOF

cat > CLAUDE.md <<'EOF'
# Demo shop

A tiny shop backend used to try never-say-it-twice.

- Use npm to install dependencies.
- Keep functions small and named after what they return.
- Deploy with `scripts/deploy.sh`.
- Keep functions small and named after what they return.
EOF

cat > README.md <<'EOF'
# Demo shop

Fake project for trying never-say-it-twice. Not real code.
EOF

# FAKE values only: they exist to prove the plugin never keeps them.
cat > .env <<'EOF'
APP_SECRET_KEY=FAKE-demo-secret-9f8e7d
DB_PASSWORD="FAKE demo password 4711"
STRIPE_KEY=FAKE_stripe_demo_key_000
EOF
printf '.env\n__pycache__/\n' > .gitignore

git add -A
git commit -qm "Demo shop"

git checkout -q -b feature/redesign
cat > app/checkout.py <<'EOF'
"""Checkout page logic, redesigned."""


def checkout_title():
    return "Checkout (new)"
EOF
git commit -qam "Redesign checkout"
git checkout -q main

echo "Demo project ready in $dir"
echo "  branch to merge: feature/redesign"
echo "  tests: 'make test' passes; 'sh scripts/run-tests.sh' fails (APP_ENV is not set)"
echo "  CLAUDE.md: a duplicated line and a stale one (scripts/deploy.sh does not exist)"
