"""Regression tests for the sealed-step guards in execution_review.

These guards decide whether post-decision replay data may be opened at all.
Previously they had no direct test: only untyped failures were observed
elsewhere.
"""
import json
import types
from pathlib import Path

import pytest

from lol_coach import execution_review as er


def _write_manifest(output: Path, steps, **extra):
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"steps": steps, **extra}
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def _index(source="S" * 64, rows=None):
    return types.SimpleNamespace(source=source, rows=rows or {})


def test_unsealed_steps_refuse_execution_review(tmp_path):
    _write_manifest(tmp_path, [{"status": "completed"}, {"status": "pending"}])
    with pytest.raises(ValueError, match="all decisions must be sealed before execution review"):
        er.finish_execution_review(tmp_path, _index(), None)


def test_missing_sealed_step_file_refuses_execution_review(tmp_path):
    step = {"status": "completed", "source_sha256": "S" * 64, "at_seconds": 10.0}
    _write_manifest(tmp_path, [step], job_sha256="a" * 64, planned_stops=1)
    with pytest.raises(ValueError, match="未封存"):
        er.finish_execution_review(tmp_path, _index(), None)


def test_mixed_sources_are_rejected(tmp_path):
    steps = [{"status": "completed", "source_sha256": "S" * 64, "at_seconds": 10.0},
             {"status": "completed", "source_sha256": "T" * 64, "at_seconds": 20.0}]
    _write_manifest(tmp_path, steps)
    with pytest.raises(ValueError, match="mixed execution review sources"):
        er.finish_execution_review(tmp_path, _index(), None)


@pytest.mark.parametrize("workers", [0, 5, -1, 2.0, True])
def test_workers_bound_is_enforced(tmp_path, workers):
    step = {"status": "completed", "source_sha256": "S" * 64, "at_seconds": 10.0}
    _write_manifest(tmp_path, [step])
    with pytest.raises(ValueError, match="workers must be between one and four"):
        er.finish_execution_review(tmp_path, _index(), None, workers=workers)


def test_tampered_hindsight_feed_is_rejected(tmp_path, monkeypatch):
    step = {"status": "completed", "source_sha256": "S" * 64, "at_seconds": 10.0}
    _write_manifest(tmp_path, [step])
    feed_root = tmp_path / "feeds"
    (feed_root / ("S" * 64)).mkdir(parents=True)
    (feed_root / ("S" * 64) / "events.json").write_text(
        json.dumps({"source_sha256": "S" * 64, "checksum": "wrong", "events": []}), encoding="utf-8")
    monkeypatch.setattr(er, "FEED_ROOT", feed_root)
    with pytest.raises(ValueError, match="invalid execution event source"):
        er.finish_execution_review(tmp_path, _index(), None)


def test_feed_from_another_source_is_rejected(tmp_path, monkeypatch):
    step = {"status": "completed", "source_sha256": "S" * 64, "at_seconds": 10.0}
    _write_manifest(tmp_path, [step])
    feed_root = tmp_path / "feeds"
    (feed_root / ("S" * 64)).mkdir(parents=True)
    (feed_root / ("S" * 64) / "events.json").write_text(
        json.dumps({"source_sha256": "T" * 64, "checksum": "x", "events": []}), encoding="utf-8")
    monkeypatch.setattr(er, "FEED_ROOT", feed_root)
    with pytest.raises(ValueError, match="invalid execution event source"):
        er.finish_execution_review(tmp_path, _index(), None)

def test_observation_window_caps_at_thirty_seconds():
    assert er.observation_window(100.0, 1000.0, 2000.0) == 130.0
    assert er.observation_window(100.0, 120.0, 2000.0) == 120.0
    assert er.observation_window(100.0, 1000.0, 110.0) == 110.0
