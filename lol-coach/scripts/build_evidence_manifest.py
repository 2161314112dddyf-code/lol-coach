"""Build a machine-readable manifest of every evidence path cited in tracked docs.

The manifest records, for each cited local path, whether it exists, whether it
is tracked in git, its size and SHA-256.  It does not publish private content:
only paths and hashes become public, so a holder of the original files can
verify what the reports were based on.

Usage:
    python -m scripts.build_evidence_manifest [--root PATH] [--output PATH]
"""
import argparse
import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

EVIDENCE_PATH = re.compile(r"((?:reports|docs|data)/[\w./\-\u4e00-\u9fff]+\.(?:json|jsonl|xml|log|csv|md|png))")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tracked_files(root):
    out = subprocess.run(
        ["git", "-C", str(root), "-c", "safe.directory=*", "-c", "core.quotepath=false", "ls-files"],
        capture_output=True,
    )
    if out.returncode != 0:
        raise SystemExit("git ls-files failed; run this inside the repository")
    return out.stdout.decode("utf-8").splitlines()


def git_head(root):
    out = subprocess.run(
        ["git", "-C", str(root), "-c", "safe.directory=*", "rev-parse", "HEAD"],
        capture_output=True,
    )
    return out.stdout.decode("utf-8").strip() or None


def cited_paths(text):
    """Unique cited evidence paths in first-seen order."""
    seen = {}
    for match in EVIDENCE_PATH.finditer(text):
        path = match.group(1)
        seen.setdefault(path, 0)
        seen[path] += 1
    return list(seen)


def build(root, package):
    tracked = set(tracked_files(root))
    markdown = [Path(root) / rel for rel in tracked if rel.endswith(".md")]
    references, items = {}, {}
    for doc in markdown:
        for path in cited_paths(doc.read_text(encoding="utf-8", errors="replace")):
            references[path] = references.get(path, 0) + 1
    for path, count in sorted(references.items()):
        candidate = Path(package) / path
        if not candidate.exists():
            candidate = Path(root) / path
        rel = str(candidate.relative_to(root)).replace("\\", "/") if candidate.exists() else None
        item = {"references": count, "exists": candidate.is_file(), "tracked": bool(rel and rel in tracked)}
        if item["exists"]:
            item["bytes"] = candidate.stat().st_size
            item["sha256"] = sha256(candidate)
            item["relative_path"] = rel
        items[path] = item
    present = sum(1 for item in items.values() if item["exists"])
    public = sum(1 for item in items.values() if item["tracked"])
    return {
        "schema": "evidence-manifest/v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_head": git_head(root),
        "summary": {
            "unique_cited_paths": len(items),
            "present_locally": present,
            "publicly_tracked": public,
            "missing_everywhere": len(items) - present,
            "public_openable_ratio": round(public / len(items), 4) if items else None,
        },
        "items": items,
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    default_pkg = Path(__file__).resolve().parents[1]
    parser.add_argument("--root", type=Path, default=default_pkg.parent)
    parser.add_argument("--package", type=Path, default=default_pkg)
    parser.add_argument("--output", type=Path, default=default_pkg / "docs" / "evidence-manifest.json")
    args = parser.parse_args(argv)
    manifest = build(args.root.resolve(), args.package.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(manifest["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
