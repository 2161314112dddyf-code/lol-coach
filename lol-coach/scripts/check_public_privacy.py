"""Fail CI if a tracked file leaks a contributor-local user-profile path.

Public copies of this project must not contain paths such as
``C:\\Users\\<user>\\Documents\\League of Legends\\Replays``.  Research scripts
use :mod:`lol_coach.local_paths` (environment variables) instead.

Usage:
    python -m scripts.check_public_privacy [--root PATH]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

# Placeholder names that are intentionally used in tests and documentation.
ALLOWED_ACCOUNTS = frozenset({"<user>", "<account>", "user", "USER", "Student", "example",
                              "WECHAT_USER", "NAME"})

LOCAL_USER_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+([^\\/\s'\"`)\]]+)")
TEXT_SUFFIXES = {".py", ".json", ".md", ".ps1", ".cmd", ".txt", ".yml", ".yaml",
                 ".toml", ".html", ".js", ".css", ".csv", ".ini", ".cfg"}
SPECIAL_NAMES = {".gitignore", ".gitattributes"}


def find_violations(text):
    """Return [(line_number, matched_path, account)] for local user-profile paths."""
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        if "privacy-gate: allow" in line:
            continue
        for match in LOCAL_USER_PATH.finditer(line):
            account = match.group(1)
            if account in ALLOWED_ACCOUNTS or account.startswith("<"):
                continue
            out.append((number, match.group(0), account))
    return out


def tracked_files(root):
    out = subprocess.run(
        ["git", "-C", str(root), "-c", "safe.directory=*", "-c", "core.quotepath=false", "ls-files"],
        capture_output=True,
    )
    if out.returncode != 0:
        raise SystemExit("git ls-files failed; run this inside the repository")
    return [p for p in out.stdout.decode("utf-8").splitlines() if p]


def scan(root):
    violations = []
    for rel in tracked_files(root):
        path = Path(root) / rel
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in SPECIAL_NAMES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for number, matched, account in find_violations(text):
            violations.append({"file": rel, "line": number, "path": matched, "account": account})
    return violations


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    violations = scan(args.root)
    if violations:
        print(f"{len(violations)} local user-profile path(s) in tracked files:", file=sys.stderr)
        for item in violations[:50]:
            print(f"  {item['file']}:{item['line']}: {item['path']}", file=sys.stderr)
        return 1
    print("no contributor-local user-profile paths in tracked files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
