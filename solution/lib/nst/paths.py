"""Where things live. Everything the plugin writes is under <project>/.claude/."""
import os
import subprocess

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NST_BIN = os.path.join(PLUGIN_ROOT, "bin", "nst")


def git(root, *args, timeout=5):
    """Run a local git command; return stdout stripped, or None on any failure."""
    try:
        out = subprocess.run(
            ["git", "-C", root] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
        return out.stdout.decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001
        return None


def project_root(cwd=None):
    """CLAUDE_PROJECT_DIR, else the git top level of cwd, else cwd."""
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and os.path.isdir(env):
        return os.path.realpath(env)
    cwd = cwd or os.getcwd()
    top = git(cwd, "rev-parse", "--show-toplevel")
    if top and os.path.isdir(top):
        return os.path.realpath(top)
    return os.path.realpath(cwd)


def store_dir(root):
    return os.path.join(root, ".claude", "never-say-it-twice")


def memory_json(root):
    return os.path.join(store_dir(root), "memory.json")


def memory_md(root):
    return os.path.join(store_dir(root), "MEMORY.md")


def state_dir(root, create=True):
    d = os.path.join(store_dir(root), ".state")
    if create and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    gi = os.path.join(d, ".gitignore")
    if create and not os.path.exists(gi):
        with open(gi, "w") as f:
            f.write("# never-say-it-twice per-session scratch: never committed\n*\n")
    return d


def rules_dir(root):
    return os.path.join(root, ".claude", "rules")


def rel(root, path):
    """A path relative to the project root, with forward slashes, or None if outside it."""
    if not path:
        return None
    p = path if os.path.isabs(path) else os.path.join(root, path)
    p = os.path.realpath(p)  # same resolution as the root (e.g. macOS /var -> /private/var)
    try:
        r = os.path.relpath(p, os.path.realpath(root))
    except ValueError:
        return None
    if r == ".." or r.startswith(".." + os.sep):
        return None
    return r.replace(os.sep, "/")


def git_user(root):
    return git(root, "config", "user.name") or os.environ.get("USER") or "unknown"
