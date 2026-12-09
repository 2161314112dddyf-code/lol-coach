"""Refusal tests for the map bundle trust root (map_pipeline.load_bundle).

The hash check decides whether local map geometry may be associated with a
public patch.  It previously had no direct test.
"""
import json

import pytest

from lol_coach import map_pipeline


def _bundle(root, patch="16.20", skin="Default", evidence_path="maps/16.20/Default/grid.bin",
            sha256="0" * 64):
    directory = root / "data" / "maps" / patch / skin
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(
        json.dumps({"base_grid": {"source": {"evidence_path": evidence_path, "sha256": sha256}}}),
        encoding="utf-8")
    target = root / "data" / evidence_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"not the reviewed grid")
    return target


@pytest.mark.parametrize("patch,skin", [("16", "Default"), ("16.20", "bad skin"),
                                        ("../16.20", "Default"), ("16.20", "")])
def test_invalid_patch_or_skin_is_refused(tmp_path, patch, skin):
    with pytest.raises(ValueError, match="Invalid patch or skin"):
        map_pipeline.load_bundle(tmp_path, patch, skin)


def test_stored_grid_hash_mismatch_is_refused(tmp_path):
    _bundle(tmp_path)
    with pytest.raises(ValueError, match="Stored grid hash mismatch"):
        map_pipeline.load_bundle(tmp_path, "16.20", "Default")


def test_missing_manifest_is_not_silently_ignored(tmp_path):
    (tmp_path / "data" / "maps" / "16.20" / "Default").mkdir(parents=True)
    with pytest.raises(OSError):
        map_pipeline.load_bundle(tmp_path, "16.20", "Default")
