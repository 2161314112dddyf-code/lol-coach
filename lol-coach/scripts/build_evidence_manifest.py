"""Build a machine-readable manifest of every evidence path cited in tracked docs.

The manifest records, for each cited local path, where it is cited, whether it
exists, whether it is tracked in git, its size and SHA-256.  It does not
publish private content: only paths, citations and hashes become public, so a
holder of the original files can verify what the reports were based on.

Three kinds of "missing" are distinguished so the number is honest:
  * missing           - claimed as evidence, not present anywhere
  * missing_example   - a placeholder used to illustrate a path
  * missing_command   - an output/input path inside a documented command example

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

# Longest extension first: "stdout.jsonl" must not be truncated to "stdout.json".
# "txt" is included because reports cite "x.txt/.json" as shorthand for two files.
EVIDENCE_PATH = re.compile(
    r"((?:reports|docs|data)/[\w./\-\u4e00-\u9fff]+?\.(?:jsonl|json|xml|log|csv|txt|md|png))")
# An absolute http(s) URL is a source reference, not a local evidence path.
URL = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%\-]+")
# "data/a.json和reports/b.json" is two paths, but a Chinese filename keeps 和.
CONJUNCTION = re.compile(r"[和及与](?=(?:reports|docs|data)/)")
# "reports/x.txt/.json" is shorthand for reports/x.txt and reports/x.json.
COMPOUND = re.compile(r"^(?P<base>.+)\.(?P<a>jsonl|json|xml|log|csv|txt|md|png)/\.(?P<b>jsonl|json|xml|log|csv|txt|md|png)$")
COMPOUND_IN_TEXT = re.compile(
    r"((?:reports|docs|data)/[\w./\-\u4e00-\u9fff]+?)\.(jsonl|json|xml|log|csv|txt|md|png)/\.(jsonl|json|xml|log|csv|txt|md|png)")
COMMAND_LINE = re.compile(r"(?:^|\s)(?:python|\.venv[\\/]|&\s*\$py|powershell)|--(?:output|bundle|sequence|snapshot|scan|input|replay|game-log|at)\b")


def expand(raw):
    """Expand conjunctions and compound extension shorthands into real paths."""
    compound = COMPOUND.match(raw)
    if compound:
        return [f"{compound.group('base')}.{compound.group('a')}",
                f"{compound.group('base')}.{compound.group('b')}"]
    return [part for part in CONJUNCTION.split(raw) if EVIDENCE_PATH.fullmatch(part)]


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


def cite(text):
    """Paths cited in one line of text (URLs stripped, shorthand expanded)."""
    clean = URL.sub(" ", text)
    clean = COMPOUND_IN_TEXT.sub(
        lambda m: f"{m.group(1)}.{m.group(2)} {m.group(1)}.{m.group(3)}", clean)
    found = []
    for match in EVIDENCE_PATH.finditer(clean):
        found.extend(expand(match.group(1)))
    return found


def cited_paths(text):
    """Unique cited evidence paths in first-seen order."""
    seen = {}
    for path in cite(text):
        seen.setdefault(path, 0)
        seen[path] += 1
    return list(seen)


def citations(root):
    """Map path -> [{"at": "doc#L12", "text": "..."}] for every tracked Markdown file."""
    out = {}
    for rel in tracked_files(root):
        if not rel.endswith(".md"):
            continue
        for number, line in enumerate((Path(root) / rel).read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for path in cite(line):
                out.setdefault(path, []).append({"at": f"{rel}#L{number}", "text": line.strip()})
    return out


def classify_missing(path, cites):
    if "example" in path.lower():
        return "missing_example"
    if any(COMMAND_LINE.search(cite["text"]) for cite in cites):
        return "missing_command"
    return "missing"


def build(root, package):
    root, package = Path(root), Path(package)
    tracked = set(tracked_files(root))
    refs = citations(root)
    items = {}
    for path, cites in sorted(refs.items()):
        candidates = [package / path, root / path]
        for citation in cites:
            candidates.append((root / citation["at"].split("#")[0]).parent / path)
            candidates.append((root / citation["at"].split("#")[0]).parent.parent / path)
        found = next((candidate for candidate in candidates if candidate.is_file()), None)
        rel = found.relative_to(root).as_posix() if found is not None else None
        item = {
            "references": len(cites),
            "cited_in": [citation["at"] for citation in cites[:5]],
            "exists": found is not None,
            "tracked": bool(rel and rel in tracked),
        }
        if found is not None:
            item.update(bytes=found.stat().st_size, sha256=sha256(found), relative_path=rel,
                        status="public" if item["tracked"] else "local_only")
        else:
            item["status"] = classify_missing(path, cites)
        items[path] = item
    public = sum(1 for i in items.values() if i["tracked"])
    local = sum(1 for i in items.values() if i["exists"] and not i["tracked"])
    missing = [name for name, i in items.items() if not i["exists"]]
    illustrative = [name for name in missing if items[name]["status"] in ("missing_example", "missing_command")]
    return {
        "schema": "evidence-manifest/v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_head": git_head(root),
        "summary": {
            "unique_cited_paths": len(items),
            "present_locally": len(items) - len(missing),
            "publicly_tracked": public,
            "local_only": local,
            "missing_everywhere": len(missing),
            "missing_illustrative": len(illustrative),
            "missing_unexplained": len(missing) - len(illustrative),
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
