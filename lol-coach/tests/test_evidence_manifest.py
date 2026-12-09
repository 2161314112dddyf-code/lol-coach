"""Unit tests for the evidence manifest builder (pure parts only).

The committed docs/evidence-manifest.json is generated on a machine that holds
the private evidence; CI only exercises the extraction/classification logic.
"""
import json
from pathlib import Path

from scripts import build_evidence_manifest as builder


def test_cited_paths_are_unique_and_ordered():
    text = ("see reports/a.json and docs/b.md, again reports/a.json "
            "and data/private/x/run.json plus https://example.com/c.json")
    assert builder.cited_paths(text) == ["reports/a.json", "docs/b.md", "data/private/x/run.json"]


def test_build_manifest_classifies_present_local_and_missing(tmp_path, monkeypatch):
    root = tmp_path
    package = root / "lol-coach"
    package.mkdir()
    report = package / "reports" / "note.md"
    report.parent.mkdir(parents=True)
    report.write_text("evidence: data/local.json and data/gone.json", encoding="utf-8")
    (package / "data").mkdir()
    (package / "data" / "local.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(builder, "tracked_files", lambda _root: ["lol-coach/reports/note.md"])
    monkeypatch.setattr(builder, "git_head", lambda _root: "deadbeef")
    manifest = builder.build(root, package)
    assert manifest["schema"] == "evidence-manifest/v1"
    assert manifest["git_head"] == "deadbeef"
    items = manifest["items"]
    assert items["data/local.json"]["exists"] is True
    assert items["data/local.json"]["sha256"]
    assert items["data/local.json"]["tracked"] is False
    assert items["data/gone.json"]["exists"] is False
    assert manifest["summary"]["unique_cited_paths"] == 2
    assert manifest["summary"]["missing_everywhere"] == 1
    assert manifest["summary"]["public_openable_ratio"] == 0.0


def test_committed_manifest_is_well_formed():
    path = Path(__file__).resolve().parents[1] / "docs" / "evidence-manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert manifest["schema"] == "evidence-manifest/v1"
    assert manifest["items"]
    for name, item in manifest["items"].items():
        assert isinstance(name, str) and name
        assert set(item) >= {"references", "exists", "tracked"}
        if item["exists"]:
            assert item["sha256"] and len(item["sha256"]) == 64

def test_urls_are_not_counted_as_local_evidence():
    text = ("见 https://ddragon.leagueoflegends.com/cdn/16.20.1/data/en_US/champion/Ivern.json "
            "与 data/a.json")
    assert builder.cited_paths(text) == ["data/a.json"]


def test_conjunction_and_compound_shorthands_expand():
    assert builder.cited_paths("见 data/a.json和reports/b.md") == ["data/a.json", "reports/b.md"]
    assert builder.cited_paths("见 reports/x.txt/.json") == ["reports/x.txt", "reports/x.json"]


def test_missing_references_are_classified():
    cite = [{"at": "docs/a.md#L1", "text": "python -m scripts.x --output data/gone.json"}]
    assert builder.classify_missing("data/gone.json", cite) == "missing_command"
    assert builder.classify_missing("data/example-x.json", cite) == "missing_example"
    assert builder.classify_missing("data/plain.json", [{"at": "d#L1", "text": "prose"}]) == "missing"
