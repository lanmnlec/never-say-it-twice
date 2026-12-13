#!/usr/bin/env python3
"""Single entry point for every hook: `python3 run_hook.py <Event>` with the hook JSON on stdin.

Fails open: whatever goes wrong, it prints nothing it shouldn't and exits 0, so a bug in this
plugin can never stop the person's work. Set NST_DEBUG=1 to see tracebacks on stderr.
"""
import json
import os
import sys

sys.dont_write_bytecode = True  # write nothing outside the project, not even .pyc
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        from nst import hooks

        answer = hooks.handle(event, payload)
        if answer:
            sys.stdout.write(json.dumps(answer))
    except BaseException:  # noqa: BLE001 - fail open, always
        if os.environ.get("NST_DEBUG"):
            import traceback

            traceback.print_exc()
        try:
            from nst import audit, paths

            audit.log(paths.project_root(), "error", event=event)
        except BaseException:  # noqa: BLE001
            pass
    sys.exit(0)


if __name__ == "__main__":
    main()
